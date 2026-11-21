"""The ECU's inputs and outputs: what each is doing right now, and having the ECU switch one output on.

Both are FT Manager's. Its Diagnostic Panel shows what the ECU's real-time packet (command 262, which the ECU
sends unasked) says of every input (what it measures, the voltage on it, whether the ECU takes its reading for
sound) and of every output (what it does, whether its pin is on, whether its driver reports a fault). The Test
button of its outputs screen has the ECU switch one output on, to try the wiring before an engine depends on it.

The test, as FT Manager's own code does it (Device.ManualOutTest and the handlers of that button):
  - one request: command 513 on parameter 207, the output's number and 500 (taken here to be milliseconds);
  - sent again every 240 ms for as long as the mouse button is held on Test, and no longer. The ECU is never
    told to stop: it stops by itself when the requests stop coming;
  - nothing is sent when the ECU is not connected, the output has no function, it drives the motor of an
    electronic wastegate, the ECU is powered from USB alone, or the engine has been started.
What the ECU does with an output during those 500 ms is its firmware's business: nothing in the request says how
long an injector opens or a coil charges, and FT Manager sends the same request for every kind of output. FuelTech's
own notes say this much: "The injectors will pulse when the test button is pressed" (its injectors' manual), and
"Added ignition output test (5 pulses)" (the notes of version 3.10). Neither has been measured here; the README
says so.

fttune sends exactly that request, at that pace, and holds to the same refusals. What it adds is its own:
  - testing is switched on by a person first, for this ECU, after reading what it can do (Bench.arm), and
    switches itself off again;
  - the engine speed has to read nought too;
  - one output at a time, and a hold ends by itself after some seconds (HOLD_S): it has to be pressed again;
  - every test is written to the ECU's journal, with what the ECU said of the output meanwhile.
"""
import collections
import time

from . import catalog, places
from .i18n import later, said, tr
from .link import SEND_RAM
from ftflash import packet                                          # noqa: E402  (link made it importable)
from ftflash.bootmap import ECU                                     # noqa: E402

# ---- the real-time packet ------------------------------------------------------------------------------------------
# RealTimeValues.UpdateRealTime_V0..V14: where each layout version of the packet keeps the ECU's flags, its inputs
# and its outputs. The layout version is the packet's first field, the flags follow it. For each version: how many
# bytes of flags, where the inputs begin, how many inputs, how many outputs. An input is seven bytes; after the
# inputs come the function of each output (two bytes each), then one bit for each output's pin, then one bit for
# each output's fault. (ftflash.model.ACTIVE_MAP_OFFSET is the same walk through the same code, for the map slot.)
LAYOUTS = {0: (8, 74, 11, 20), 1: (8, 76, 11, 20), 2: (8, 90, 11, 20), 3: (8, 90, 20, 32), 4: (8, 100, 20, 32),
           5: (8, 100, 20, 32), 6: (8, 104, 20, 32), 7: (8, 104, 20, 32), 8: (8, 30, 20, 32), 9: (8, 26, 20, 32),
           10: (16, 34, 20, 32), 11: (16, 38, 20, 32), 12: (16, 38, 20, 32), 13: (20, 42, 20, 32), 14: (20, 46, 20, 32)}
FLAGS_AT, INPUT_BYTES = 2, 7
# RealTimeFlagsType.SetData_V2_V0: the flags used here, as bits counted from the first byte's highest
IGNITION_ON, USB_POWER, ENGINE_STARTED, FTSPARK, TEST_RUNNING = 8, 16, 39, 40, 62
NO_MEASURE = 0xFFFF                     # an input that measures nothing (InSensorRealTime's MeasureType at first)
# InSensorStatusFlagsType.SensorStateEnum
INPUT_OFF, INPUT_OK, INPUT_ERROR = 0, 1, 2
INPUT_STATES = {INPUT_OFF: "off", INPUT_OK: "ok", INPUT_ERROR: "error"}
# The outputs in the order FT Manager counts them (InOutSensors' indices; an output's number is its place here, from
# one): the blue ones (A, the injectors' by default), the gray ones (B, the ignition's), the yellow ones (C), then
# those only the larger ECUs have.
OUTPUTS = ([("A", n) for n in range(1, 9)] + [("B", n) for n in range(1, 9)] + [("C", n) for n in range(1, 5)] +
           [("A", n) for n in range(9, 17)] + [("C", n) for n in range(5, 9)])
COLOURS = {"A": "blue", "B": "gray", "C": "yellow"}
INPUTS = 20

Input = collections.namedtuple("Input", "number measure volts raw state overflow underflow wrong_sample")
Output = collections.namedtuple("Output", "number function on fault")
Seen = collections.namedtuple("Seen", "version ignition engine_started usb_power ftspark test_running inputs outputs")


def read(payload):
    """What one real-time packet says (a Seen); None for one cut short or of a layout version FT Manager 5.72 does
    not know. Inputs and outputs are numbered from one, as FT Manager numbers them."""
    if len(payload) < 2:
        return None
    version = int.from_bytes(payload[:2], "big")
    shape = LAYOUTS.get(version)
    if shape is None:
        return None
    flag_bytes, inputs_at, input_count, output_count = shape
    outputs_at = inputs_at + INPUT_BYTES * input_count
    pins_at = outputs_at + 2 * output_count
    faults_at = pins_at + 4
    if len(payload) < faults_at + 4:
        return None
    # BitMisc.ToReverseBitArray: bit n of a field is bit 7 - n % 8 of its byte n // 8
    bit = lambda at, n: bool(payload[at + n // 8] & (0x80 >> n % 8))
    flag = lambda n: n < 8 * flag_bytes and bit(FLAGS_AT, n)
    inputs = []
    for index in range(input_count):
        at = inputs_at + INPUT_BYTES * index
        status = payload[at + 6]
        inputs.append(Input(index + 1, int.from_bytes(payload[at:at + 2], "big"),
                            int.from_bytes(payload[at + 2:at + 4], "big", signed=True) / 1000.0,
                            int.from_bytes(payload[at + 4:at + 6], "big", signed=True),
                            status & 0x1F, bool(status & 0x80), bool(status & 0x40), bool(status & 0x20)))
    outputs = [Output(index + 1, int.from_bytes(payload[outputs_at + 2 * index:outputs_at + 2 * index + 2], "big"),
                      bit(pins_at, index), bit(faults_at, index)) for index in range(output_count)]
    return Seen(version, flag(IGNITION_ON), flag(ENGINE_STARTED), flag(USB_POWER), flag(FTSPARK), flag(TEST_RUNNING),
                inputs, outputs)


# ---- what an output does -------------------------------------------------------------------------------------------
# OutSensor.OutputFunctionEnum: a function's number is its group times 256 plus its place in the group. FT Manager's
# Test button goes by the group and by four functions (the electronic wastegates' motors).
NO_FUNCTION = 0
INJECTOR_GROUPS, COIL_GROUPS = (1, 2, 8, 9), (3, 7)
# The kinds a function is told apart by here, for what a person is told before testing one. Injectors and coils go
# by FuelTech's groups; the others are named here by FuelTech's keys, each for what FT Manager calls it in English
# (data/names.json, "outputs"). Anything else is "other": whatever is wired to it switches on.
KINDS = {
    "starter": ("STARTER",),                                                                # "Engine starter"
    "nitrous": ("Dry_Nitro_1", "Dry_Nitro_2", "Wet_Nitro_1", "Wet_Nitro_2",                 # "Progressive nitrous ..."
                "ProNitro_1", "ProNitro_2", "ProNitro_3", "ProNitro_4", "ProNitro_5", "ProNitro_6"),   # "Pro-Nitrous stage #n"
    # "Fuel pump", "Cold start", "Cold start auxiliary", the water-methanol pump and solenoid, the timers of
    # mechanical fuel injection
    "fuel": ("Bomba", "Part_Frio", "AUXPUMP", "WMI_PUMP_OUT", "WMI_SOLENOID_OUT") + tuple("MECHFUEL_%d" % n for n in range(1, 9)),
    # what holds the car or sets it moving: transbrake, line lock, converter lock-up, the gearbox's solenoids, the
    # differential's, the delay box, and an electric drive's contactors, direction and brakes
    "vehicle": ("TransbreakPulse", "TransbreakPulse_Sec", "LINELOCK", "LOCKUP", "BURNOUT", "BRACKET", "GearChange",
                "GEARCHANGE_RESET", "GEARCHANGE_R", "GEARCHGMNGR_UP", "GEARCHGMNGR_DN", "DiffCtrl_Eng_1", "DiffCtrl_Eng_2",
                "AUTOGBOX_PRESSURE", "AUTOGBOX_ACCUMULATOR", "EV_TORQUE_PER_PWM", "EV_INVERTER_POWERUP", "EV_ENABLE_ALL",
                "EV_ENABLE_DCDC", "EV_ENABLECHARGE", "EV_POWERCONTACTOR_POS", "EV_POWERCONTACTOR_NEG", "EV_MOTOR_BRAKE",
                "EV_MOTOR_FORWARD", "EV_MOTOR_REVERSE", "EV_PARK_BRAKE", "SERVOBRAKE")
               + tuple("GEARCHANGE_%d" % n for n in range(1, 11)) + tuple("AUTOGBOX_SOLEN_%d" % n for n in range(1, 9)),
}
_KIND_OF = {key: kind for kind, keys in KINDS.items() for key in keys}
# FT Manager refuses to test these, and sends the person to its eGate calibration instead
EGATE = ("EGATE1_MA", "EGATE1_MB", "EGATE2_MA", "EGATE2_MB")
# How long one hold lasts before it ends by itself and has to be pressed again, in seconds, by kind. fttune's own
# numbers, none of them FuelTech's (FT Manager holds for as long as the mouse button is down): short where what is
# switched on heats up, floods or moves the car, longer where it only has to be watched.
HOLD_S = {"injector": 5.0, "coil": 5.0, "starter": 5.0, "nitrous": 3.0, "vehicle": 10.0, "fuel": 30.0, "other": 60.0}
TEST_PARAMETER, TEST_MS = 207, 500      # Device.ManualOutTest: the parameter it writes to, and for how long it asks
BEAT_S = 0.24                           # FT Manager asks again this long after each request, while the button is held
GAP_S = 1.0                             # a hold is over once nothing was asked for this long (the ECU has stopped by then)
ARMED_S = 600.0                         # testing switches itself off after this long without a test
# How old the ECU's word on its state may be for a test to be asked for. How often a real ECU sends its real-time
# packet is not known here (the simulated one: four times a second), so this is generous; the engine speed, which
# comes with the live values many times a second, has to be fresh and nought as well.
STATE_OLD_S = 10.0


def _in_the_app():
    """Said after "started with --allow-writes" in the installed app, where that switch is in the icon's menu."""
    return " " + tr("In the fttuner app, that is Allow writing to the ECU, in its icon's menu.") if places.installed() else ""


def function_key(number):
    """FuelTech's key for an output's function by its number ("Ign_Cil_1"); None where its names were not made on
    this computer or it has none for the number."""
    found = catalog.fueltech_names().get("outputs", {}).get(str(int(number)))
    return found["key"] if found else None


def function_number(key):
    """The number of an output's function by FuelTech's key, as a tune file names it; None for one not known."""
    for number, found in catalog.fueltech_names().get("outputs", {}).items():
        if found["key"] == key:
            return int(number)
    return None


def function_name(number):
    """What FT Manager calls an output's function, in the language of the request."""
    found = catalog.fueltech_names().get("outputs", {}).get(str(int(number)))
    return tr(found["name"]) if found and found.get("name") else tr("Function %d") % int(number)


def kind(number):
    """What kind of thing an output's function switches: "injector", "coil", "starter", "nitrous", "fuel", "vehicle"
    or "other"; None for an output with no function."""
    if int(number) == NO_FUNCTION:
        return None
    group = int(number) >> 8
    if group in INJECTOR_GROUPS:
        return "injector"
    if group in COIL_GROUPS:
        return "coil"
    return _KIND_OF.get(function_key(number), "other")


def cautions():
    """What a person is told before testing an output of each kind, in the language of the request."""
    return {
        "injector": tr("An injector tested with fuel pressure in the rail puts fuel into the engine: it floods the "
                       "cylinder, washes the oil off its wall and can fill it until the engine locks. Test injectors "
                       "with the fuel pump off (its fuse or relay out) and the rail without pressure, a few seconds "
                       "at a time."),
        "coil": tr("A coil being tested heats up, and its spark is tens of thousands of volts. Give the spark somewhere "
                   "to go (the plug in place, or a spark tester earthed to the engine), keep hands and tools off the "
                   "coil and its lead, and fuel and its vapour away. A few seconds at a time: a coil that gets hot is "
                   "being overloaded."),
        "starter": tr("The starter turns the engine. Gearbox in neutral, hands, tools and clothing clear of belts and "
                      "fans, and nobody under the car."),
        "nitrous": tr("The solenoid opens: with the bottle open, nitrous (and fuel, on a wet system) flows into an "
                      "engine that is not running. Close the bottle and let the line empty first."),
        "fuel": tr("Fuel, or water-methanol, is pumped or let through: look for leaks, and for where it goes with the "
                   "engine stopped. A pump run dry wears."),
        "vehicle": tr("This holds the car or sets it moving (transbrake, line lock, gearbox or differential solenoids, an "
                      "electric drive). Wheels chocked or off the ground, nobody in front of or behind the car."),
        "other": tr("Whatever is wired to the output switches on: keep hands and tools clear of fans, belts, the "
                    "throttle and anything else that moves."),
    }


def pin(number):
    """An output by its number: (its letter and number as FuelTech's tune names it, "A1"; its wire's colour; its
    number among the outputs of that colour)."""
    letter, place = OUTPUTS[int(number) - 1]
    return "%s%d" % (letter, place), COLOURS[letter], place


def test_request(number, slot=0, product_id=None, milliseconds=TEST_MS):
    """Have the ECU switch one output on for half a second (Device.ManualOutTest): a write to working memory of
    parameter 207, at place 0, 0: the output's number, then the time. An ECU of the FT450's class counts its outputs
    without two blue ones it does not have."""
    number = int(number)
    if product_id is not None and 400 <= product_id < 500 and number > 6:
        number -= 2
    return packet.build(ECU, SEND_RAM, TEST_PARAMETER.to_bytes(2, "big") + bytes(2) + number.to_bytes(2, "big") +
                        int(milliseconds).to_bytes(2, "big"), adjust=slot)


# ---- a session's inputs and outputs --------------------------------------------------------------------------------

class Bench:
    """The inputs and outputs of what a session has open, and its output tests. Everything a test needs to know is
    asked of the session under the session's own lock; the ECU is asked outside it."""

    def __init__(self, session):
        self.session = session
        self.armed = None               # (the unit testing is switched on for, when it was last used)
        self.test = None                # the hold under way, or just over: see _begin
        self.last = None                # what came of the latest one, for the page: {"output", "seconds", "said"}

    # ---- what there is ---------------------------------------------------------------------------------------------

    def _seen(self):
        """(what the ECU's latest real-time packet says, how old it is in seconds, its layout version); (None, None,
        None) with no ECU, (None, age, version) for a packet that cannot be read."""
        unit = self.session.unit
        if unit is None or self.session.status is None:
            return None, None, None
        payload, age = unit.live.realtime_seen()
        if payload is None:
            return None, None, None
        return read(payload), age, int.from_bytes(payload[:2], "big") if len(payload) >= 2 else None

    def _locked(self):
        """Why testing cannot be switched on at all for what is connected (kept for later), or None."""
        session = self.session
        if session.unit is None or session.status is None:
            return later(lambda: tr("No ECU is connected."))
        if session.source == "usb" and not session.allow_writes:
            return later(lambda: tr("A test has the ECU switch an output on. On a real ECU fttune does that only when it "
                                    "was started with --allow-writes.") + _in_the_app())
        return None

    def _why_not(self, seen, age, version):
        """Why no output can be tested right now (kept for later, to be said in a page's language), or None."""
        session = self.session
        locked = self._locked()
        if locked is not None:
            return locked
        if session.ecu_taken():
            return later(lambda: tr("The ECU is busy with a capture, a tune being sent or a log being read out: try again "
                                    "when that is over."))
        if seen is None:
            if version is not None and version not in LAYOUTS:
                return later(lambda: tr("This firmware says what its inputs and outputs do in a way fttune does not know "
                                        "(layout %d), so it cannot tell that the engine is stopped.") % version)
            return later(lambda: tr("The ECU has not said yet what state it is in."))
        if age is None or age > STATE_OLD_S:
            return later(lambda: tr("The ECU has stopped saying what state it is in."))
        if seen.usb_power:
            return later(lambda: tr("The ECU is powered from USB alone, so its outputs have nothing to switch: switch the "
                                    "ignition on."))
        rpm = session._rpm_now()
        if seen.engine_started or rpm is None or rpm != 0:
            return later(lambda: tr("The engine is running, or fttune cannot see that it is not. Outputs are tested with "
                                    "the engine stopped and the ignition on."))
        return None

    @staticmethod
    def _never(seen, one):
        """Why an output with a function is not tested here whatever the engine does, or None."""
        if function_key(one.function) in EGATE:
            return tr("An electronic wastegate's motor is not tested here: FT Manager tests it with the wastegate's "
                      "calibration.")
        if seen.ftspark and kind(one.function) == "coil":
            return tr("This ECU fires its coils through an FTSPARK. FT Manager tests those from a screen of their own, "
                      "which fttune does not have.")
        return None

    def _tune_pins(self, tune):
        """The inputs and outputs a tune assigns, for when no ECU says what they do: (inputs, outputs) as state()
        lists them, without anything live."""
        channels = catalog.channels(tune.compat)
        by_key = {channel.key: channel for channel in channels.values()}
        inputs, outputs = [], []
        for number in range(1, INPUTS + 1):
            place = "IOSensors/Config_In_%d" % number
            measure = by_key.get(tune.setting(place + "/MeasureType"))
            if tune.setting(place + "/ChConfig/ChMode") in (None, "Disabled") or measure is None:
                continue
            inputs.append({"number": number, "measure": measure.id, "label": measure.label, "unit": measure.unit,
                           "volts": None, "state": None, "flags": []})
        for number in range(1, len(OUTPUTS) + 1):
            name, colour, place = pin(number)
            function = function_number(tune.setting("IOSensors/Config_%s/OutputFunction" % name))
            if not function:
                continue
            outputs.append({"number": number, "pin": name, "colour": colour, "place": place, "function": function,
                            "key": function_key(function), "label": function_name(function), "kind": kind(function),
                            "on": None, "fault": None, "can": False, "why": None})
        return inputs, outputs

    def state(self):
        """What the page shows of the inputs and outputs:
        {"live": whether an ECU says what they do right now, "age": how old that is in seconds,
         "inputs": [{"number", "measure" (the channel's number), "label", "unit", "volts", "state" ("ok", "error" or
                     "off"), "flags" (of "overflow", "underflow", "wrong_sample")}], those that measure something,
         "outputs": [{"number", "pin" ("B1"), "colour", "place", "function", "key", "label", "kind", "on", "fault",
                      "can": whether it can be tested at all, "why": why not}], those with a function,
         "idle": how many outputs have no function,
         "can": whether an output can be tested now, "why": why not, "armed": whether a person switched testing on,
         "locked": why testing cannot be switched on at all (a real ECU fttune may not write to), or None,
         "engine": {"started", "usb_power", "rpm"}, "testing": the hold under way ({"output", "seconds", "left"}) or
         None, "last": what came of the latest one, "hold_s": HOLD_S, "cautions": what to know of each kind,
         "simulated": {"engine": "running" or "stopped"} for a simulated ECU}.
        With no ECU, the inputs and outputs are those the tune on show assigns, with nothing live."""
        session = self.session
        with session._lock:
            self._look()
            seen, age, version = self._seen()
            why = self._why_not(seen, age, version)
            found = {"live": seen is not None, "age": None if age is None else round(age, 2), "inputs": [], "outputs": [],
                     "idle": 0, "can": why is None, "why": why, "armed": self._armed(), "locked": self._locked(),
                     "engine": None,
                     "testing": None, "last": self.last, "hold_s": HOLD_S, "cautions": cautions(), "simulated": None}
            if session.source == "demo" and session.demo is not None:
                found["simulated"] = {"engine": "stopped" if session.demo.engine.stopped else "running"}
            if seen is None:
                tune = session._shown_tune()
                if tune is not None:
                    found["inputs"], found["outputs"] = self._tune_pins(tune)
                return found
            channels = catalog.channels(session.compat) if session.compat is not None else {}
            for one in seen.inputs:
                channel = channels.get(one.measure)
                if one.measure == NO_MEASURE or (one.state == INPUT_OFF and channel is None):
                    continue
                flags = [name for name, on in (("overflow", one.overflow), ("underflow", one.underflow),
                                               ("wrong_sample", one.wrong_sample)) if on]
                found["inputs"].append({"number": one.number, "measure": one.measure,
                                        "label": channel.label if channel is not None else tr("Channel %d") % one.measure,
                                        "unit": channel.unit if channel is not None else "", "volts": round(one.volts, 3),
                                        "state": INPUT_STATES.get(one.state, "off"), "flags": flags})
            for one in seen.outputs:
                if one.function == NO_FUNCTION:
                    found["idle"] += 1
                    continue
                name, colour, place = pin(one.number)
                why_not = self._never(seen, one)
                found["outputs"].append({
                    "number": one.number, "pin": name, "colour": colour, "place": place, "function": one.function,
                    "key": function_key(one.function), "label": function_name(one.function), "kind": kind(one.function),
                    "on": one.on, "fault": one.fault, "can": why_not is None, "why": why_not})
            found["engine"] = {"started": seen.engine_started, "usb_power": seen.usb_power, "ignition": seen.ignition,
                               "rpm": session._rpm_now()}
            test = self.test
            if test is not None and not test["over"]:
                held = time.monotonic() - test["began"]
                found["testing"] = {"output": test["output"], "seconds": round(held, 1),
                                    "left": round(max(0.0, test["limit"] - held), 1)}
            return found

    def brief(self):
        """For the session's own state: whether testing is switched on, and the output being tested."""
        test = self.test
        return {"armed": self._armed(), "testing": test["output"] if test is not None and not test["over"] else None}

    # ---- switching testing on --------------------------------------------------------------------------------------

    def _armed(self):
        armed = self.armed
        return armed is not None and armed[0] is self.session.unit and time.monotonic() - armed[1] <= ARMED_S

    def arm(self, on):
        """A person switches the testing of outputs on, for the ECU connected now, or off. ValueError, with the
        reason, where no output could be tested anyway (no ECU, a real one that fttune may not write to)."""
        session = self.session
        with session._lock:
            if not on:
                self._end(tr("Testing was switched off."))
                self.armed = None
                return self.brief()
            locked = self._locked()
            if locked is not None:
                raise ValueError(locked)
            self.armed = (session.unit, time.monotonic())
            return self.brief()

    # ---- a hold ----------------------------------------------------------------------------------------------------

    def _begin(self, one, unit, who):
        name = pin(one.number)[0]
        what = kind(one.function)
        self.test = {"output": one.number, "pin": name, "function": one.function, "kind": what, "unit": unit, "who": who,
                     "began": time.monotonic(), "last": time.monotonic(), "asked": time.monotonic(), "limit": HOLD_S[what],
                     "requests": 0,
                     "over": False, "said": None, "on_seen": False, "flag_seen": False, "fault_seen": False}

    def _end(self, said=None):
        """The hold under way is over: note what came of it, and write it into the ECU's journal. (With the session's
        lock held.)"""
        test = self.test
        if test is None:
            return
        self.test = None
        seconds = round(max(0.0, test["last"] - test["began"]), 1)
        self.last = {"output": test["output"], "seconds": seconds, "said": said or test["said"]}
        if test["requests"]:
            session = self.session
            slot = session._slot_in_use()
            session._journal_entry({
                "what": "output test", "output": test["pin"], "number": test["output"], "function": function_key(test["function"])
                or test["function"], "kind": test["kind"], "seconds": seconds, "requests": test["requests"],
                # what the ECU's real-time packet said meanwhile: its own word on what a test does
                "pin_seen_on": test["on_seen"], "test_flag_seen": test["flag_seen"], "fault_seen": test["fault_seen"],
                "who": test["who"], "slot": None if slot is None else slot + 1})

    def _look(self):
        """Close a hold nothing was asked of for a while, and take in what the ECU says of the output meanwhile.
        (With the session's lock held.)"""
        test = self.test
        if test is None:
            return
        seen = self._seen()[0]
        if seen is not None and test["output"] <= len(seen.outputs) and not test["over"]:
            one = seen.outputs[test["output"] - 1]
            test["on_seen"] |= one.on
            test["fault_seen"] |= one.fault
            test["flag_seen"] |= seen.test_running
        if time.monotonic() - test["asked"] > GAP_S or test["unit"] is not self.session.unit:
            self._end()

    def tidy(self):
        """Called now and then (the session's own keeping): a hold the page let go of without saying so is closed."""
        with self.session._lock:
            self._look()

    def beat(self, number, who="page"):
        """Ask the ECU once more to hold this output on (for the next half second): what a page sends, again and
        again, for as long as a person holds the output's button. The first of them begins a hold.
        Returns {"output", "seconds": held so far, "left": seconds until the hold ends by itself}.
        ValueError, with the reason, when the output is not switched on."""
        session = self.session
        number = int(number)
        with session._lock:
            self._look()
            seen, age, version = self._seen()
            why = self._why_not(seen, age, version)
            if why is not None:
                self._end(why)
                raise ValueError(why)
            if not self._armed():
                raise ValueError(tr("Testing outputs is not switched on: switch it on first, on the page."))
            if not 1 <= number <= len(seen.outputs):
                raise ValueError(tr("This ECU has no output %d.") % number)
            one = seen.outputs[number - 1]
            if one.function == NO_FUNCTION:
                raise ValueError(tr("This output has no function: there is nothing to test."))
            never = self._never(seen, one)
            if never is not None:
                raise ValueError(never)
            test = self.test
            if test is not None and test["output"] != number:
                if not test["over"]:
                    raise ValueError(tr("Another output is being tested: one at a time."))
                self._end()
                test = None
            if test is not None and test["over"]:
                test["asked"] = time.monotonic()        # still held: it stays over until it was let go of
                raise ValueError(test["said"])
            if test is None:
                self._begin(one, session.unit, who)
                test = self.test
            now = test["asked"] = time.monotonic()
            if now - test["began"] >= test["limit"]:
                test["over"] = True
                test["said"] = later(lambda seconds=test["limit"]: tr("Stopped after %d seconds, so that nothing stays "
                                                                      "on by accident. Let go and press again to go on.") % seconds)
                raise ValueError(test["said"])
            unit, slot, product = session.unit, session._slot_in_use() or 0, session.status.product_id
            self.armed = (unit, now)
        try:
            unit.test_output(number, slot, product)
        except IOError as exc:
            why = later(lambda exc=exc: tr("The ECU did not take the test: %s.") % said(exc).rstrip("."))
            with session._lock:
                if self.test is test:
                    test["said"] = why
                    self._end()
            raise ValueError(why)
        with session._lock:
            if self.test is test:
                test["requests"] += 1
                test["last"] = time.monotonic()
            held = time.monotonic() - test["began"]
            return {"output": number, "seconds": round(held, 1), "left": round(max(0.0, test["limit"] - held), 1)}

    def stop(self):
        """The button was let go of: the hold is over. (Nothing is sent: the ECU stops by itself.)"""
        with self.session._lock:
            self._look()
            self._end()
            return self.brief()

    def forget(self):
        """The session is closed, or the ECU gone."""
        self._end()
        self.armed = self.last = None
