"""Command line: inspect a firmware file, rehearse on a virtual ECU, check or update a real one."""
import argparse
import os
import subprocess
import sys
import tempfile
import time
import traceback

from . import bootmap, ftfw, model
from .clock import Clock, VirtualClock
from .device import Device
from .sim import panel
from .sim.ecu import SimTransport, VirtualEcu
from .transport import TransportError
from .updater import (REALTIME_LISTEN_S, Options, Refused, UpdateError, Updater, map_slot_count,
                      save_settings_backup)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGETS = {bootmap.ECU: "engine computer", bootmap.DASH: "display", bootmap.USB: "USB bridge",
           bootmap.CAN: "CAN module"}
UNIT_PRESETS = {
    "old": dict(version=50000, ecu_boot=190, dash_boot=190, usb_version=230, usb_boot=220),
    "current": dict(version=55000, ecu_boot=198, dash_boot=198, usb_version=240, usb_boot=235),
}
LANGUAGE_NUMBERS = {"PT": 0, "EN": 1, "ES": 2}

WARNINGS = """Before you continue:
  - Engine off, ignition ON. The battery must hold up for several minutes (connect a charger if unsure).
  - Laptop on mains power and kept awake. Do not unplug the USB cable.
  - Do NOT switch the ignition off while a processor is rewriting its bootloader (the tool says when).
    That is the one interruption that cannot be recovered from - the same is true with FT Manager.
  - This tool is not made or approved by FuelTech. It follows FT Manager's procedure and was rehearsed
    against a simulated ECU; the simulation cannot prove how real hardware behaves."""


def keep_awake(command=("caffeinate", "-i", "-s")):
    """Stop the Mac from going to sleep for as long as this process lives. None if that is not possible."""
    try:
        return subprocess.Popen(list(command) + ["-w", str(os.getpid())], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return None


class ScaledClock:
    """Unit time that runs ``speed`` times faster than the wall clock, for watchable rehearsals."""

    def __init__(self, speed):
        self.speed = speed
        self._now = 0.0

    def now(self):
        return self._now

    def sleep(self, seconds):
        if seconds > 0:
            time.sleep(seconds / self.speed)
            self._now += seconds


class ConsoleUi:
    """Prints what the update is doing; for rehearsals also the virtual unit's view."""

    def __init__(self, out, ecu=None, live=False):
        self.out, self.ecu, self.live = out, ecu, live
        self._shown = None
        self._drawn = 0
        self._last_draw = 0.0
        self._tenth = None

    def _write(self, text=""):
        self.out.write(text + "\n")

    def _view(self):
        return panel.render(self.ecu)

    def _erase_live(self):
        if self._drawn:
            self.out.write("\x1b[%dA\x1b[J" % self._drawn)
            self._drawn = 0

    def _draw_live(self, force=False):
        if not (self.live and self.ecu):
            return
        if not force and time.monotonic() - self._last_draw < 0.05:
            return
        self._erase_live()
        lines = self._view()
        self.out.write("\n".join(lines) + "\n")
        self.out.flush()
        self._drawn = len(lines)
        self._last_draw = time.monotonic()

    def snapshot(self, always=False):
        """In a non-interactive log: print the unit's view whenever what it shows has changed."""
        if self.ecu is None or self.live:
            return
        lines = self._view()
        key = "\n".join(lines[1:-1])            # ignore the clock and the "last event" line
        if always or key != self._shown:
            self._shown = key
            self._write()
            for line in lines:
                self._write("    " + line)
            self._write()

    def _line(self, text):
        if self.live:
            self._erase_live()
            self._write(text)
            self._draw_live(force=True)
        else:
            self._write(text)

    def stage(self, text):
        self.snapshot()
        self._tenth = None
        self._line("==> " + text)

    def note(self, text):
        if self.ecu is not None and text.startswith("Settings backup saved"):
            text = "Settings backup taken (rehearsal only: the virtual unit's copy is not kept)"
        self._line("    " + text)

    def warn(self, text):
        self._line("  ! " + text)

    def progress(self, done, total, what):
        if self.live:
            self._draw_live()
            return
        if total >= 20:
            # a real update takes minutes: report every 10 %; a rehearsal log only needs the halves
            wanted = range(1, 11) if self.ecu is None else (5, 10)
            tenth = (what, done * 10 // total)
            if tenth != self._tenth and tenth[1] in wanted:
                self._tenth = tenth
                self._write("    %s %d%%" % (what, tenth[1] * 10))

    def finish(self):
        if self.live:
            self._draw_live(force=True)
        else:
            self.snapshot(always=True)


def _version_number(text, scale):
    """'5.72' -> 57200 (scale 10000) or '1.98' -> 198 (scale 100)."""
    major, _, minor = text.partition(".")
    return int(major) * scale + int(minor or 0) * (scale // 100)


def _load(path, out):
    try:
        return ftfw.load(path)
    except ftfw.FtfwError as exc:
        out.write("%s: %s\n" % (path, exc))
    except OSError as exc:
        out.write("%s: cannot be read (%s)\n" % (path, exc.strerror or exc))
    return None


# ---- inspect ---------------------------------------------------------------------------------

def cmd_inspect(args, out, **_):
    fw = _load(args.file, out)
    if fw is None:
        return 2
    out.write("%s firmware %s  (%s)\n" % (fw.name or "unnamed", model.version_text(fw.version),
                                         os.path.basename(args.file)))
    if fw.fw_can:
        out.write("for a module on the CAN network\n")
    else:
        out.write("for the %s, product variant %d\n" % (model.PRODUCT_NAMES.get(fw.product_id, "product %d" % fw.product_id),
                                                        fw.product_var))
    out.write("\n  %-22s %-16s %-11s %-8s %-21s %10s  %s\n"
              % ("image", "goes to", "chip", "version", "addresses", "size", "language"))
    for m in fw.files:
        chip = bootmap.CI_NAMES[m.ci] if m.ci < len(bootmap.CI_NAMES) else str(m.ci)
        languages = " ".join(part for part in m.language.split("|") if part)
        out.write("  %-22s %-16s %-11s %-8s 0x%08X-0x%08X %7d KB  %-9s %s\n"
                  % (m.name, TARGETS.get(m.dev, "device %d" % m.dev), chip, model.version_text(m.version), m.start,
                     m.end, len(m.data) // 1024, languages, "bootloader updater" if m.boot_updater else ""))
    return 0


# ---- simulate --------------------------------------------------------------------------------

def _virtual_unit(fw, args, clock):
    unit = dict(UNIT_PRESETS[args.unit])
    if args.firmware:
        unit["version"] = _version_number(args.firmware, 10000)
    if args.bootloader:
        unit["ecu_boot"] = unit["dash_boot"] = _version_number(args.bootloader, 100)
    if args.bridge:
        unit["usb_version"] = _version_number(args.bridge, 100)
    unit["language"] = LANGUAGE_NUMBERS[args.language.upper()]
    unit["product_id"] = fw.product_id
    unit["product_var"] = fw.product_var
    unit["display"] = any(m.dev == bootmap.DASH for m in fw.files)
    unit["active_map"] = args.active_map - 1
    return VirtualEcu(clock, catalog=[fw], **unit)


def _update_options(args, backup_dir):
    return Options(backup_dir=backup_dir, language=getattr(args, "install_language", None),
                   allow_factory_reset=args.allow_factory_reset, reinstall=args.reinstall,
                   allow_low_usb_voltage=getattr(args, "accept_low_usb_voltage", False),
                   force_recover=getattr(args, "force_recover", False), active_map_checked=args.active_map_checked)


def _fully_updated(ecu, fw):
    """None if the virtual unit ended up fully updated and undamaged; otherwise what is wrong."""
    if ecu.bricked:
        return "BRICKED: " + ", ".join(ecu.bricked)
    if ecu.version != fw.version:
        return "the unit reports %s, not %s" % (model.version_text(ecu.version), model.version_text(fw.version))
    for chip in ecu.chips.values():
        if chip.mode == "absent":
            continue
        if chip.mode != "app":
            return "%s is not running firmware (%s)" % (chip.name, chip.mode)
    return None


def cmd_simulate(args, out, **_):
    fw = _load(args.file, out)
    if fw is None:
        return 2
    with tempfile.TemporaryDirectory(prefix="ftflash-rehearsal-") as scratch:
        unsuitable = Updater(None, fw)._unsuitable_file()
        if unsuitable:
            out.write("Refused: %s\n" % unsuitable)
            return 1
        cut = None
        if args.pull_cable_at is not None or args.cut_power_at is not None:
            reference = _virtual_unit(fw, args, VirtualClock())
            try:
                Updater(Device(SimTransport(reference), clock=reference.clock), fw, clock=reference.clock,
                        options=_update_options(args, scratch)).run()
            except UpdateError as exc:
                out.write("Refused: %s\n" % exc)
                return 1
            percent = args.pull_cable_at if args.pull_cable_at is not None else args.cut_power_at
            cut = max(1, reference.requests * percent // 100)
        live = out.isatty() and not args.fast if hasattr(out, "isatty") else False
        clock = VirtualClock() if args.fast or not live else ScaledClock(args.speed)
        ecu = _virtual_unit(fw, args, clock)
        before = ecu.version
        transport = SimTransport(ecu, unplug_after=cut if args.pull_cable_at is not None else None)
        if args.cut_power_at is not None:
            ecu.power_cut_at_request = cut
        ui = ConsoleUi(out, ecu, live)
        out.write("Rehearsal on a simulated %s - no real hardware is involved.\n"
                  % model.PRODUCT_NAMES.get(fw.product_id, "ECU"))
        ui.snapshot(always=True)
        problem, report = None, None
        try:
            report = Updater(Device(transport, clock=clock), fw, clock=clock, ui=ui,
                             options=_update_options(args, scratch)).run()
        except Refused as exc:
            ui.finish()
            out.write("Refused: %s\n" % exc)
            return 1
        except UpdateError as exc:
            problem = str(exc)
        if problem and cut is not None:
            ui.finish()
            if args.pull_cable_at is not None:
                out.write("\n--- rehearsed fault: USB cable pulled after %d requests ---\n" % cut)
                out.write("The update stopped: %s\n" % problem)
                out.write("--- cable plugged back in; running the update again ---\n\n")
            else:
                out.write("\n--- rehearsed fault: power cut after %d requests ---\n" % cut)
                out.write("The update stopped: %s\n" % problem)
                out.write("--- power restored; running the update again ---\n\n")
                ecu.power_on()
            problem, report = None, None
            options = _update_options(args, scratch)
            options.reinstall = True
            try:
                report = Updater(Device(SimTransport(ecu), clock=clock), fw, clock=clock, ui=ui, options=options).run()
            except UpdateError as exc:
                problem = str(exc)
        for _ in range(2):
            if problem or report is None or report.finished:
                break
            ui.finish()
            out.write("\n--- that run only repaired the USB bridge; running the update again, as it asked ---\n\n")
            options = _update_options(args, scratch)
            options.reinstall = True
            try:
                report = Updater(Device(SimTransport(ecu), clock=clock), fw, clock=clock, ui=ui, options=options).run()
            except UpdateError as exc:
                problem = str(exc)
        ui.finish()
        problem = problem or _fully_updated(ecu, fw)
        if problem:
            out.write("Rehearsal result: FAILED - %s\n" % problem)
            return 1
        out.write("Rehearsal result: unit updated from %s to %s, nothing damaged, maps %s. (%d requests, %.0f s "
                  "of unit time)\n" % (model.version_text(before), model.version_text(ecu.version),
                                       "ERASED by factory reset" if ecu.maps_were_reset else "untouched",
                                       ecu.requests, ecu.clock.now()))
        return 0


# ---- talking to a real unit ------------------------------------------------------------------

class Session:
    """A connection to the unit with everything that crosses it written to a trace file."""

    def __init__(self, args, out, connect, clock, purpose):
        from . import usb
        self.out = out
        self.clock = clock or Clock()
        self.raw = connect() if connect else usb.UsbTransport()
        if connect is None:
            keep_awake()                    # a sleeping laptop is a pulled cable
        os.makedirs(args.trace_dir, exist_ok=True)
        self.trace_path = os.path.join(args.trace_dir, "ftflash-%s-%s.trace.txt"
                                       % (time.strftime("%Y%m%d-%H%M%S"), purpose))
        self._trace_file = open(self.trace_path, "w")
        self.transport = usb.TraceTransport(self.raw, self._trace_file, self.clock)
        self.device = Device(self.transport, clock=self.clock)

    def layout_problem(self):
        check = getattr(self.raw, "layout_problem", None)
        return check() if check else None

    def note(self, text):
        """Put a remark into the trace file."""
        try:
            self._trace_file.write(text + "\n")
            self._trace_file.flush()
        except (OSError, ValueError):
            pass

    def close(self):
        try:
            self.raw.close()
        except TransportError:
            pass
        self._trace_file.close()


def _open_session(args, out, connect, clock, purpose):
    try:
        session = Session(args, out, connect, clock, purpose)
    except TransportError as exc:
        out.write("%s\n" % exc)
        return None
    problem = session.layout_problem()
    if problem:
        out.write("This unit's USB interface is not what FT Manager expects: %s.\nNothing was sent to it.\n" % problem)
        session.close()
        return None
    return session


def _describe_unit(out, status, usb, map_slots=None, active_map=None):
    """``map_slots`` None: the map slots were not looked at; ``active_map`` None: the unit did not say."""
    if status is not None and status.product_id in model.VALID_PRODUCT_IDS:
        out.write("%s   serial %s   language %s\n" % (model.PRODUCT_NAMES[status.product_id], status.serial,
                                                      model.LANGUAGES.get(status.language, "not set (%d)" % status.language)))
        out.write("  firmware    %s  (engine %s, display %s, compatibility %d, variant %d)\n"
                  % (model.version_text(status.version), model.version_text(status.version_ecu),
                     model.version_text(status.version_ui), status.compat, status.product_var))
        out.write("  bootloader  engine %s, display %s\n" % (model.version_text(status.boot_ecu),
                                                             model.version_text(status.boot_ui)))
        if map_slots is not None and active_map is not None and active_map >= map_slots:
            out.write("  maps        slot %d is in use (firmware of this generation should have %d)\n"
                      % (active_map + 1, map_slots))
        elif map_slots is not None and active_map is not None:
            out.write("  maps        slot %d of %d is in use\n" % (active_map + 1, map_slots))
        elif map_slots is not None:
            out.write("  maps        %d slots; the unit did not report which one is in use\n" % map_slots)
    else:
        out.write("The ECU's normal firmware is not answering.\n")
    if usb is not None:
        out.write("  USB bridge  firmware %s, bootloader %s, %s processor, %.2f V at the unit\n"
                  % (model.version_text(usb.version), model.version_text(usb.boot_version),
                     model.USB_PROCESSOR_NAMES.get(usb.processor, "unknown"), usb.voltage))
    else:
        out.write("  USB bridge  did not answer its status request\n")


def _describe_plan(out, plan, fw):
    out.write("\nUpdating to %s %s would do this:\n" % (fw.name, model.version_text(fw.version)))
    for name, action in plan.images:
        out.write("  %-22s %s\n" % (name, action))
    for note in plan.notes:
        out.write("  ! %s\n" % note)


def cmd_probe(args, out, connect=None, clock=None, **_):
    fw = None
    if args.file:
        fw = _load(args.file, out)
        if fw is None:
            return 2
    session = _open_session(args, out, connect, clock, "probe")
    if session is None:
        return 2
    try:
        if fw is None:
            device = session.device
            device.discard_stale_input()
            status, usb = device.get_status_info(bootmap.ECU), device.boot_get_usb_status()
            if status is not None and status.product_id in model.VALID_PRODUCT_IDS:
                heard = device.listen_for_realtime(REALTIME_LISTEN_S)
                active = model.active_map_slot(heard) if heard is not None else None
                _describe_unit(out, status, usb, map_slot_count(status), active if active is not None and active < 5 else None)
            else:
                _describe_unit(out, status, usb)
            return 0
        plan = Updater(session.device, fw, clock=session.clock, options=Options(skip_backup=True)).plan()
        if plan.status is None and plan.usb is None and plan.refusal and plan.state == "running":
            out.write("Refused: %s\n" % plan.refusal)
            return 1
        _describe_unit(out, plan.status, plan.usb, plan.map_slots, plan.active_map)
        if plan.refusal:
            out.write("\nAn update with this file would be refused: %s\n" % plan.refusal)
            return 1
        if plan.state != "running":
            for note in plan.notes:
                out.write("  ! %s\n" % note)
            return 0
        _describe_plan(out, plan, fw)
        return 0
    finally:
        session.close()
        out.write("\nNothing on the unit was changed. Trace: %s\n" % session.trace_path)


def cmd_backup(args, out, connect=None, clock=None, **_):
    session = _open_session(args, out, connect, clock, "backup")
    if session is None:
        return 2
    try:
        session.device.discard_stale_input()
        status = session.device.get_status_info(bootmap.ECU)
        if status is None or status.product_id not in model.VALID_PRODUCT_IDS:
            out.write("The ECU's firmware is not running (ignition on?), so its settings memory cannot be read.\n")
            return 1
        path = save_settings_backup(session.device, status, args.backup_dir, ConsoleUi(out))
        out.write("Backup complete: %s\n" % path)
        return 0
    except UpdateError as exc:
        out.write("%s\n" % exc)
        return 1
    finally:
        session.close()


def rehearse(fw, plan, options):
    """Run the same update against a virtual copy of the unit. None if it went well, else what went wrong."""
    status, usb = plan.status, plan.usb
    clock = VirtualClock()
    try:
        twin = VirtualEcu(clock, catalog=[fw], product_id=status.product_id, product_var=status.product_var,
                          version=status.version, compat=status.compat, language=status.language,
                          serial=("".join(c if c.isascii() and c.isalnum() else "0"
                                          for c in status.serial if c != ".") + "0" * 17)[:17],
                          ecu_boot=status.boot_ecu, dash_boot=status.boot_ui or 198,
                          usb_version=usb.version if usb else 240, usb_boot=usb.boot_version if usb else 235,
                          display=any(m.dev == bootmap.DASH for m in fw.files), active_map=plan.active_map or 0,
                          realtime_layout=14 if plan.active_map is not None else None)
        with tempfile.TemporaryDirectory(prefix="ftflash-rehearsal-") as scratch:
            twin_options = Options(**dict(options.__dict__, backup_dir=scratch))
            Updater(Device(SimTransport(twin), clock=clock), fw, clock=clock, options=twin_options).run()
    except UpdateError as exc:
        return str(exc)
    return _fully_updated(twin, fw)


def cmd_update(args, out, connect=None, clock=None, input_fn=None, **_):
    fw = _load(args.file, out)
    if fw is None:
        return 2
    session = _open_session(args, out, connect, clock, "update")
    if session is None:
        return 2
    started = False
    try:
        options = _update_options(args, args.backup_dir)
        ui = ConsoleUi(out)
        updater = Updater(session.device, fw, clock=session.clock, ui=ui, options=options)
        plan = updater.plan()
        if plan.refusal and plan.status is None and plan.usb is None and plan.state == "running":
            out.write("Refused: %s\n" % plan.refusal)
            return 1
        _describe_unit(out, plan.status, plan.usb, plan.map_slots, plan.active_map)
        if plan.refusal:
            out.write("\nRefused: %s\nNothing on the unit was changed.\n" % plan.refusal)
            return 1
        if plan.state == "running":
            _describe_plan(out, plan, fw)
            problem = rehearse(fw, plan, options)
            if problem:
                out.write("\nRehearsal on a virtual copy of this unit FAILED: %s\nThe real unit was not touched.\n"
                          % problem)
                return 1
            out.write("\nRehearsal on a virtual copy of this unit (same versions, same file): passed.\n")
        else:
            for note in plan.notes:
                out.write("  ! %s\n" % note)
            out.write("\nNo rehearsal is possible in this state; the update will resume where it can.\n")
        out.write("\n%s\n\n" % WARNINGS)
        prompt = "Type UPDATE to start, anything else to cancel: "
        out.write(prompt + "\n")
        try:
            answer = (input_fn or input)(prompt)
        except EOFError:
            answer = ""
        if answer.strip() != "UPDATE":
            out.write("Cancelled. Nothing on the unit was changed.\n")
            return 1
        started = True
        try:
            report = updater.run(confirmed=plan)
        except KeyboardInterrupt:
            out.write("\nInterrupted. Whatever was being written is incomplete, and the unit is most likely still "
                      "in update mode.\nIf the tool had just said a bootloader is being rewritten, leave the unit "
                      "powered for a minute.\nThen run the update again to resume.\n")
            return 130
        if not report.finished:
            out.write("\nNot finished yet:\n")
            for note in report.notes:
                out.write("  ! %s\n" % note)
            return 1
        out.write("\nDone.\n" if not report.notes else "\nWritten, with something to check:\n")
        for note in report.notes:
            out.write("  ! %s\n" % note)
        now = model.version_text(report.after.version) if report.after is not None else "not confirmed yet"
        if report.before is not None:
            out.write("  firmware  %s -> %s\n" % (model.version_text(report.before.version), now))
        else:
            out.write("  firmware  now %s\n" % now)
        for name, what in report.images:
            out.write("  %-22s %s\n" % (name, what))
        if report.backup_path:
            out.write("  settings backup  %s\n" % report.backup_path)
        if report.factory_reset:
            out.write("  The unit was reset to factory defaults; the maps have to be loaded again.\n")
        return 0
    except UpdateError as exc:
        out.write("\nSTOPPED: %s\n" % exc)
        return 1
    except Exception as exc:            # a mistake in this program must not end in a bare traceback
        session.note("internal error\n" + traceback.format_exc())
        out.write("\nSTOPPED by an internal error of this program (%s: %s). The details are in the trace file.\n"
                  % (type(exc).__name__, exc))
        if started:
            out.write("Whatever was being written is incomplete, and the unit is most likely still in update mode. "
                      "If a bootloader rewrite had just been announced, leave the unit powered for a minute.\nThen "
                      "run the update again to resume.\n")
        else:
            out.write("Nothing on the unit was changed.\n")
        return 1
    finally:
        session.close()
        out.write("Trace of this session: %s\n" % session.trace_path)


# ---- argument parsing --------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(prog="ftflash", description="Update a FuelTech FT550 from macOS, rehearsed "
                                     "on a simulated ECU first. Not a FuelTech product.")
    sub = parser.add_subparsers(dest="command", metavar="command")

    p = sub.add_parser("inspect", help="show what a .ftfw firmware file contains")
    p.add_argument("file")
    p.set_defaults(run=cmd_inspect)

    def update_switches(p):
        p.add_argument("--allow-factory-reset", action="store_true",
                       help="go ahead where FT Manager would reset the unit to factory defaults (maps are erased)")
        p.add_argument("--reinstall", action="store_true", help="update even if the unit already runs this version")
        p.add_argument("--active-map-checked", action="store_true",
                       help="the unit did not report which map slot is in use, and you have checked on its screen "
                            "that it is slot 1, 2 or 3")

    p = sub.add_parser("simulate", help="rehearse an update on a virtual ECU (no hardware involved)")
    p.add_argument("file")
    p.add_argument("--unit", choices=sorted(UNIT_PRESETS), default="old",
                   help="old: firmware 5.00, bootloaders 1.90, bridge 2.30;  current: bootloaders and bridge up to date")
    p.add_argument("--firmware", metavar="X.YY", help="firmware version on the virtual unit")
    p.add_argument("--bootloader", metavar="X.YY", help="bootloader version of its processors")
    p.add_argument("--bridge", metavar="X.YY", help="firmware version of its USB bridge")
    p.add_argument("--language", choices=sorted(LANGUAGE_NUMBERS), default="EN", type=str.upper)
    p.add_argument("--active-map", type=int, choices=range(1, 6), default=1, metavar="SLOT",
                   help="map slot in use on the virtual unit, 1 to 5 (it has four slots)")
    p.add_argument("--speed", type=float, default=15.0, help="how many times faster than a real unit (default 15)")
    p.add_argument("--fast", action="store_true", help="do not wait at all")
    p.add_argument("--pull-cable-at", type=int, metavar="PERCENT", help="rehearse pulling the USB cable part way")
    p.add_argument("--cut-power-at", type=int, metavar="PERCENT", help="rehearse a power cut part way")
    update_switches(p)
    p.set_defaults(run=cmd_simulate)

    def real_unit(p, backup=False):
        p.add_argument("--trace-dir", default=os.path.join(HERE, "logs"), help="where the USB trace is written")
        if backup:
            p.add_argument("--backup-dir", default=os.path.join(HERE, "backups"),
                           help="where the copy of the settings memory is saved")

    p = sub.add_parser("probe", help="read-only check of the connected ECU (optionally against a firmware file)")
    p.add_argument("file", nargs="?")
    real_unit(p)
    p.set_defaults(run=cmd_probe)

    p = sub.add_parser("backup", help="save a copy of the connected ECU's settings memory (all maps)")
    real_unit(p, backup=True)
    p.set_defaults(run=cmd_backup)

    p = sub.add_parser("update", help="update the connected ECU")
    p.add_argument("file")
    real_unit(p, backup=True)
    update_switches(p)
    p.add_argument("--language", dest="install_language", metavar="PT|EN|ES",
                   help="display language, only for a unit that does not report one")
    p.add_argument("--accept-low-usb-voltage", action="store_true")
    p.add_argument("--force-recover", action="store_true",
                   help="try to resume although the ECU answers nothing at all")
    p.set_defaults(run=cmd_update)
    return parser


def main(argv=None, out=None, connect=None, clock=None, input_fn=None):
    out = out or sys.stdout
    parser = build_parser()
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if not getattr(args, "run", None):
        parser.print_help(out)
        return 2
    return args.run(args, out, connect=connect, clock=clock, input_fn=input_fn)
