"""What a real ECU gave for every parameter of its map slots, as recorded on this computer, read by fttune's own code.

The simulated ECU holds what fttune's own encoder made; a real one holds what its firmware keeps. The first time
fttune's own code read a real ECU the two were not the same (two blocks longer than FuelTech's converter writes
them), and only the real one's bytes could show it. So where a recording is at hand, it is read here the way an ECU
is read, and compared with what FuelTech's own reading makes of the same bytes.

A recording is its owner's data: it stays in tuner/logs/ecu/ of the main checkout, which git ignores, and is never
copied here. Without one these tests are skipped.
"""
import glob
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

from fttune import demo, edit, layout, mapfile, sending, unit
from fttune.link import Link
from fttune.session import Session

TUNER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TUNER)
RECORDED = os.path.join(ROOT.split(os.sep + os.path.join(".claude", "worktrees"))[0], "tuner", "logs", "ecu")
RECORDINGS = sorted(glob.glob(os.path.join(RECORDED, "*.json")))


def _yardstick():
    """tools/yardstick.py where FuelTech's own code can be run here, else None."""
    sys.path.insert(0, os.path.join(TUNER, "tools"))
    try:
        import yardstick
    except Exception:
        return None
    return yardstick if yardstick.harness() is not None else None


class Recorded:
    """A recording, answering as the ECU answered: what a reading asks of a unit.Unit, and nothing else."""

    def __init__(self, path):
        with open(path, encoding="utf-8") as fh:
            found = json.load(fh)
        self.status = bytes.fromhex(found["status"])
        self.in_use = found["in_use"]
        self.names = {int(slot): name for slot, name in found["names"].items()}
        self.slots = {int(slot): {int(parameter): bytes.fromhex(data) for parameter, data in held.items()}
                      for slot, held in found["slots"].items()}
        self.asked = []

    def read_kept(self, parameter, slot=0):
        self.asked.append((slot, parameter))
        if parameter in unit.SLOT_NAMES:
            return unit.encode_name(self.names.get(unit.SLOT_NAMES.index(parameter), "")), False
        data = self.slots[slot].get(parameter)
        return None if data is None else (data, False)

    def read_parameter(self, parameter, slot=0):
        found = self.read_kept(parameter, slot)
        return None if found is None else found[0]

    def slot_name(self, index, active_slot):
        return self.names.get(index, "")


def simulated(ecu, tune):
    """A simulated ECU that holds, slot for slot, the bytes the recorded one gave (``tune``: its slot in use, read).
    What it does with a write stays the simulator's own, assumed; what it holds to begin with is the real one's."""
    device = demo.DemoUnit(tune, active_slot=ecu.in_use)
    lay = layout._load(tune.compat)
    for slot, held in ecu.slots.items():
        for parameter, data in held.items():
            device.memory[(slot, parameter)] = data
    for index, name in ecu.names.items():
        device.memory[(ecu.in_use, unit.SLOT_NAMES[index])] = unit.encode_name(name)
    device.tails = {block: ecu.slots[ecu.in_use][block][len(lay.blocks[block]):] for block in tune.longer}
    device.whole = True
    return device


@unittest.skipUnless(RECORDINGS, "no recording of a real ECU on this computer")
class RecordedEcuTest(unittest.TestCase):
    def known(self):
        """The recordings of ECUs whose map format fttune has a checked layout of."""
        found = [(path, Recorded(path)) for path in RECORDINGS]
        found = [(path, ecu) for path, ecu in found if layout.known(sending._status(ecu.status).compat)]
        if not found:
            self.skipTest("fttune has no checked layout of the map format of the ECUs recorded here")
        return found

    def test_slot_in_use_is_read_as_a_tune(self):
        for path, ecu in self.known():
            with self.subTest(os.path.basename(path)):
                status = sending._status(ecu.status)
                tune = sending.read_settings(ecu, ecu.status, ecu.in_use)
                self.assertEqual((tune.compat, tune.product_id, tune.name), (status.compat, status.product_id, ecu.names[ecu.in_use]))
                self.assertFalse(tune.table(42).empty)
                # what the ECU keeps beyond the converter's bytes is told, and was not read as settings
                held = ecu.slots[ecu.in_use]
                lay = layout._load(status.compat)
                self.assertEqual(tune.longer, {block: len(held[block]) - len(lay.blocks[block]) for block in lay.blocks
                                               if layout.whole_block(status.compat, block) and block in held
                                               and len(held[block]) > len(lay.blocks[block])})
                self.assertNotIn(sending.TUNERS_PASSWORD, [parameter for _, parameter in ecu.asked])

    def test_every_other_slot_is_read_as_a_tune_too(self):
        for path, ecu in self.known():
            for slot in sorted(set(ecu.slots) - {ecu.in_use}):
                with self.subTest("%s, slot %d" % (os.path.basename(path), slot + 1)):
                    tune = sending.read_settings(ecu, ecu.status, slot, active_slot=ecu.in_use)
                    self.assertEqual((tune.name, tune.fields["Index"]), (ecu.names[slot], str(slot)))

    def test_every_slot_is_what_fueltechs_own_reading_makes_of_the_same_bytes(self):
        yardstick = _yardstick()
        if yardstick is None:
            self.skipTest("FuelTech's code cannot be run here")
        import gen_layout
        for path, ecu in self.known():
            for slot in sorted(ecu.slots):
                with self.subTest("%s, slot %d" % (os.path.basename(path), slot + 1)):
                    ours = sending.read_settings(ecu, ecu.status, slot, active_slot=ecu.in_use)
                    theirs = mapfile.MapFile("theirs", data=yardstick.read_adjust(ecu, ecu.status, slot))
                    differ = sorted(place for place, _, _ in gen_layout.compare_tunes(
                        ours, theirs, layout._load(ours.compat).tables, ours.unread))
                    # The serial number FT Manager writes enciphered with a key of its own, and its own version. And
                    # the colour of the log settings it made for a channel that had none: it makes one up at random
                    # each time where it has none of its own for the channel. Those it made come first in the list.
                    held = {parameter: data for parameter, data in ecu.slots[slot].items()}
                    before = len(layout.decode(ours.compat, held)._root.find("Datalogger/FTManagerChannels"))
                    made = len(ours._root.find("Datalogger/FTManagerChannels")) - before
                    colours = {"Datalogger/FTManagerChannels/FTManagerChannelConfig%s/Color%s" % (
                        "" if index == 0 else "[%d]" % (index + 1), which) for index in range(max(made, 0)) for which in "RGB"}
                    self.assertEqual([place for place in differ if place not in colours], ["SERIAL", "SW_Version"])

    def test_setting_changes_and_a_save_change_only_those_settings_bytes_of_what_the_ecu_held(self):
        """On a simulated ECU that holds the recorded bytes and is reached the way a real one is: a setting in a block
        the ECU keeps as the converter writes it, in one it keeps longer, and in blocks whose working copy is not
        what FT Manager's converter would write (the datalogger's, an input's)."""
        for path, ecu in self.known():
            with self.subTest(os.path.basename(path)):
                tune = sending.read_settings(ecu, ecu.status, ecu.in_use)
                lay = layout._load(tune.compat)
                wanted = [place for place in ("Config/IdlePID_KD", "Interface/DemoTime", "Datalogger/RPM_Start",
                                              "IOSensors/Config_In_13/AvrgPoints") if tune.setting(place) is not None]
                if not wanted:
                    self.skipTest("the recorded tune has none of the settings this changes")
                device = simulated(ecu, tune)
                folder = tempfile.mkdtemp(prefix="fttune-recorded-")
                self.addCleanup(shutil.rmtree, folder, True)
                session = Session(allow_writes=True, settings_from_unit=True, backups=folder, journal=folder, notes=folder,
                                  ecu_logs=folder)
                self.addCleanup(session.close)
                session.follow(lambda: device, "usb")
                deadline = time.monotonic() + 60.0
                while time.monotonic() < deadline and not session.state()["unit_settings"]["known"]:
                    time.sleep(0.05)
                self.assertEqual(session.state()["unit_settings"], {"known": True, "why": None})
                held = ecu.slots[ecu.in_use]
                blocks = set()
                for place in wanted:
                    block = lay.settings[layout.canonical(place)]["fields"][0][0]
                    blocks.add(block)
                    before = len(device.requests)
                    value = str(int(float(tune.setting(place))) + 1)
                    self.assertEqual(session.edit_setting(place, value)["after"], value, place)
                    # one write to working memory: the whole block, as long as the ECU keeps it
                    written = [(c, int.from_bytes(p[:2], "big"), len(p) - 4) for c, p in device.requests[before:] if c in (513, 514)]
                    self.assertEqual(written, [(513, block, len(held[block]))], place)
                before = len(device.requests)
                session.edit_keep()
                saved = sorted(int.from_bytes(p[:2], "big") for c, p in device.requests[before:] if c == 514)
                self.assertEqual(saved, sorted(blocks))
                for parameter, data in held.items():
                    kept = device.memory[(ecu.in_use, parameter)]
                    differing = [at for at, (a, b) in enumerate(zip(kept, data)) if a != b]
                    self.assertEqual(len(kept), len(data), parameter)
                    self.assertLessEqual(len(differing), 2 if parameter in blocks else 0, parameter)
                again = sending.read_settings(unit.Unit(session.link), device._status(), ecu.in_use)
                for place in wanted:
                    self.assertEqual(again.setting(place), str(int(float(tune.setting(place))) + 1), place)

    def test_tune_in_use_sent_to_each_other_slot_writes_what_a_rehearsal_said_and_is_confirmed(self):
        """On a simulated ECU that holds the recorded bytes: the tune of the slot in use, saved to a file and sent to
        each of the other slots. Its hashes are those of the bytes it holds, which is what the recorded ECU gave for
        the slots not in use."""
        for path, ecu in self.known():
            tune = sending.read_settings(ecu, ecu.status, ecu.in_use)
            folder = tempfile.mkdtemp(prefix="fttune-recorded-")
            self.addCleanup(shutil.rmtree, folder, True)
            saved = os.path.join(folder, "in use.ftm")
            with open(saved, "wb") as fh:
                fh.write(edit.saved(tune))
            for target in sorted(set(ecu.slots) - {ecu.in_use}):
                with self.subTest("%s, to slot %d" % (os.path.basename(path), target + 1)):
                    device = simulated(ecu, tune)
                    link = Link(device, poll_ms=2).start()
                    self.addCleanup(link.close)
                    simulated_unit = unit.Unit(link)
                    plan = sending.plan_for(saved, target, device._status(), active_slot=ecu.in_use)
                    found = sending.rehearse(simulated_unit, plan)
                    self.assertIsNone(found.problem)
                    self.assertEqual([c for c, _ in device.requests if c in (513, 514, 520, 521)], [])
                    outcome = sending.carry_out(simulated_unit, plan, settle_s=0)
                    self.assertTrue(outcome.verified, (outcome.problem, [entry["parameter"] for entry in outcome.differing],
                                                       outcome.unread))
                    self.assertEqual(outcome.to_write, found.would_write)
                    if plan.by_hash:
                        # the slot held another tune: much is written, and what the two tunes share is not
                        self.assertLess(len(outcome.written), len(plan.writes))
                        self.assertTrue(set(sending.ALWAYS) <= set(outcome.written))
                        self.assertTrue(set(tune.longer) <= set(outcome.written))       # never hashed as what is sent
                    self.assertEqual(device.active_slot, ecu.in_use)
                    # the slot in use holds what it held; the target reads as the tune sent
                    for parameter, data in ecu.slots[ecu.in_use].items():
                        self.assertEqual(device.memory[(ecu.in_use, parameter)], data, parameter)
                    read = sending.read_settings(simulated_unit, device._status(), target, active_slot=ecu.in_use)
                    self.assertEqual(read.name, tune.name)
                    for place in ("Config/IdlePID_KP", "Config/MaxRPM", "Config/EngineFlags/WheelSensorEdge"):
                        self.assertEqual(read.setting(place), tune.setting(place), place)
                    self.assertEqual(read.table(42).cells, tune.table(42).cells)
                    # and sent again, the slot holds it: only what is always written goes out
                    again = sending.carry_out(simulated_unit, plan, settle_s=0)
                    self.assertTrue(again.verified, again.problem)
                    if plan.by_hash:
                        name = unit.SLOT_NAMES[target]
                        self.assertEqual(sorted(again.written), sorted(set(sending.ALWAYS) | set(tune.longer) | {name}))


if __name__ == "__main__":
    unittest.main()
