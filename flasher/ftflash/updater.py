"""The update procedure: FT Manager's "ECU Updater" for PowerFT units, step for step.

The order of operations, the checks and the waits follow the update form of FT Manager 5.72
(docs/UPDATE-SEQUENCE.md walks through it, and lists every deliberate difference). Where this
differs it is on the cautious side:

  * Cases in which FT Manager silently resets the unit to factory defaults (downgrade, beta
    firmware on the unit, different product variant) are refused unless explicitly allowed.
  * A raw copy of the settings memory (all map slots) is saved before anything is changed.
  * A unit whose map in use sits in slot 4 or 5 is refused: FT Manager moves that map first,
    which this tool cannot do.
  * A processor that may be rewriting its bootloader is never reset: nothing is reset until
    the unit has been watched for a while, and a request that starts such a rewrite is never
    repeated late.
  * FT500-class units (PIC32 display, bootloaders older than 1.60) are refused: their path
    through the updater has not been rehearsed.
"""
import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass, field
from typing import Optional

from . import bootmap, model
from .bootmap import ARM, ARM_LPC5514, DASH, ECU, PPC5644A, PPC5645S, USB
from .clock import Clock
from .device import EXTERNAL_EEPROM, INTERNAL_FLASH, PROCESS_ERASE, PROCESS_WRITE, DeviceError

# FT Manager 5.72, Program: compatibility versions of beta firmware. Updating from one of
# these makes FT Manager reset the unit to factory defaults.
BETA_COMPAT_VERSIONS = (119, 120, 121, 122, 126, 131, 132, 134, 135, 138, 140, 141, 145, 146, 147, 148, 149, 150,
                        152, 154, 156, 158, 161, 163, 165, 167, 169, 171, 173, 175, 177, 179, 181, 184, 186, 188)

SUPPORTED_PRODUCTS = (550, 551)     # FT550 and FT550 LITE: the units this procedure has been rehearsed for
MIN_BOOT_VERSION = 160          # from here on the bootloader checks each line itself
EEPROM_SIZE = 249856            # settings + 5 map slots, the range FT Manager's own backup reads
LANGUAGE_CODES = {0: "PT", 1: "EN", 2: "ES"}
IMAGE_ATTEMPTS = 3
LOW_USB_VOLTAGE = 4.5
UPDATER_ACTIVE = (model.UPDATER_ERASING, model.UPDATER_WRITING, model.UPDATER_VERIFYING)
UPDATER_FAILED = (model.UPDATER_CRC_ERROR, model.UPDATER_FINISHED_ERROR)
UPDATER_PATIENCE_S = 600
UPDATER_QUIET_MEANS_DONE_S = 30   # a rewrite takes under 10 s; this long without a word means it is over
RESET_QUARANTINE_S = 25         # nothing is reset before the unit has been watched this long
SILENT_UNIT_PATIENCE_S = 60     # what FT Manager gives firmware to show up after a restart
CURRENT_MAP_SLOTS = 3           # Device.Adjust_Max_Count for firmware with a compatibility version above 170
REALTIME_LISTEN_S = 2.0


def map_slot_count(status):
    """How many map slots the unit's firmware has (Device.Adjust_Max_Count)."""
    if status.product_var == 800:
        return 1
    if status.compat > 170:
        return CURRENT_MAP_SLOTS
    return 4 if status.compat >= 158 else 5


def is_firmware(status):
    """Is this status reply from the unit's normal firmware (not from a bootloader-update program)?"""
    return (status is not None and status.product_id in model.VALID_PRODUCT_IDS and
            status.updater_state not in UPDATER_ACTIVE + UPDATER_FAILED + (model.UPDATER_FINISHED_SUCCESS,))


def _finished_updater(status):
    return status is not None and not is_firmware(status) and status.updater_state == model.UPDATER_FINISHED_SUCCESS


class UpdateError(Exception):
    """The update stopped. The message says what state the unit is in."""


class Refused(UpdateError):
    """Checked beforehand and declined; nothing on the unit was changed."""


class _Fatal(UpdateError):
    """A failure that must not be answered by trying the same image again."""


@dataclass
class Options:
    backup_dir: Optional[str] = None
    skip_backup: bool = False
    language: Optional[str] = None          # PT, EN or ES; only for units that do not report one
    allow_factory_reset: bool = False       # go ahead where FT Manager would wipe the maps
    reinstall: bool = False                 # update even if the unit already reports this version
    allow_low_usb_voltage: bool = False
    force_recover: bool = False             # continue although the unit answers nothing at all
    active_map_checked: bool = False        # the owner saw on the unit that the map in use is in slot 1-3


@dataclass
class Plan:
    # running: the firmware answers.  bootloader: found in update mode.  bridge: the USB bridge has no
    # working firmware.  updater-finished: a bootloader-update program has finished and is still running.
    # silent: nothing answers.  updater-active / updater-failed: always refused.
    state: str = "running"
    status: object = None
    usb: object = None
    language: Optional[str] = None
    images: list = field(default_factory=list)      # [(image name, what will happen)]
    selected: list = field(default_factory=list)
    factory_reset: bool = False
    refusal: Optional[str] = None
    notes: list = field(default_factory=list)
    map_slots: Optional[int] = None         # how many map slots the unit's firmware has
    active_map: Optional[int] = None        # the slot in use, counted from 0; None if the unit did not say
    boot_info: object = None                # the engine bootloader's identity, for a unit found in update mode


@dataclass
class Report:
    before: object = None
    after: object = None
    images: list = field(default_factory=list)      # [(image name, outcome)]
    backup_path: Optional[str] = None
    factory_reset: bool = False
    language: Optional[str] = None
    recovery: bool = False
    finished: bool = True                           # False: a first step was done; the update has to be run again
    notes: list = field(default_factory=list)       # things to check by hand; empty after a clean update


class NullUi:
    def stage(self, text):
        pass

    def note(self, text):
        pass

    def warn(self, text):
        pass

    def progress(self, done, total, what):
        pass


def product_name(product_id):
    return model.PRODUCT_NAMES.get(product_id, "product %d" % product_id)


def percent(done, total):
    """Convert.ToByte(done / total * 100): nearest whole number, halves to even."""
    return max(0, min(100, round(done / total * 100.0))) if total else 100


def plan_difference(confirmed, fresh):
    """In what respect a fresh look at the unit differs from the one the owner confirmed; None if in none."""
    def unit(plan):
        s = plan.status
        return None if s is None else (s.product_id, s.serial, s.version, s.compat, s.product_var, s.language,
                                       s.boot_ecu, s.boot_ui)

    checks = (("how it answers", confirmed.state, fresh.state),
              ("the unit or its versions", unit(confirmed), unit(fresh)),
              ("the map slot in use", confirmed.active_map, fresh.active_map),
              ("whether it gets a factory reset", confirmed.factory_reset, fresh.factory_reset),
              ("the language", confirmed.language, fresh.language),
              ("what would be written", confirmed.images, fresh.images))
    return ", ".join(what for what, before, now in checks if before != now) or None


def save_settings_backup(device, status, directory, ui=None, timestamp=None):
    """Read the unit's whole settings memory (all map slots) and store it as a file.

    Read-only as far as the unit is concerned. Returns the path of the file.
    """
    ui = ui or NullUi()
    timestamp = timestamp or (lambda: time.strftime("%Y%m%d-%H%M%S"))
    ui.stage("Saving a copy of the settings memory")
    device.set_enable_broadcast(False)
    try:
        data = device.read_memory(ECU, EXTERNAL_EEPROM, 0, EEPROM_SIZE,
                                  progress=lambda total, done, _: ui.progress(done, total, "settings backup"))
    except DeviceError as exc:
        raise UpdateError("Could not read the settings memory for the backup (%s). Nothing was changed." % exc)
    finally:
        device.set_enable_broadcast(True)
    if len(data) != EEPROM_SIZE:
        raise UpdateError("The settings backup came back with %d bytes instead of %d. Nothing was changed."
                          % (len(data), EEPROM_SIZE))
    serial = "".join(c for c in status.serial if c.isalnum()) or "unknown"
    base = "ft%d-%s-v%d-%s" % (status.product_id, serial, status.version, timestamp())
    path = os.path.join(directory, base + ".eeprom.bin")
    try:
        os.makedirs(directory, exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        with open(path, "rb") as fh:
            stored = fh.read()
        info = {"what": "raw copy of the ECU's external EEPROM (settings and all map slots), bytes 0..%d"
                        % (EEPROM_SIZE - 1),
                "product": status.product_id, "serial": status.serial, "firmware_version": status.version,
                "compat_version": status.compat, "language": status.language, "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest()}
        with open(os.path.join(directory, base + ".json"), "w") as fh:
            json.dump(info, fh, indent=1)
    except OSError as exc:
        raise UpdateError("The settings backup could not be written to %s (%s). Nothing was changed."
                          % (directory, exc.strerror or exc))
    if stored != data:
        raise UpdateError("The settings backup file could not be verified after writing. Nothing was changed.")
    ui.note("Settings backup saved: %s" % path)
    return path


class Updater:
    def __init__(self, device, firmware, clock=None, ui=None, options=None, timestamp=None):
        self.device = device
        self.firmware = firmware
        self.clock = clock or Clock()
        self.ui = ui or NullUi()
        self.options = options or Options()
        self.timestamp = timestamp or (lambda: time.strftime("%Y%m%d-%H%M%S"))
        self.report = Report()
        self._first_contact = None      # when this unit was first looked at
        self._changed = False           # a request that changes the unit's state has been sent
        self._rewrite_started = None    # name of the image whose bootloader-update program was last started

    # ---- looking before touching ---------------------------------------------------------

    def plan(self):
        """Read-only: find out what state the unit is in and what an update would do."""
        plan = Plan()
        plan.refusal = self._unsuitable_file()
        if plan.refusal:
            return plan
        self.ui.stage("Checking the ECU")
        self.device.discard_stale_input()
        if self._first_contact is None:
            self._first_contact = self.clock.now()
        plan.status = self.device.get_status_info(ECU)
        plan.usb = self.device.boot_get_usb_status()
        try:
            if is_firmware(plan.status):
                self._plan_running(plan)
            else:
                self._plan_stopped(plan)
        except DeviceError as exc:
            plan.refusal = "The unit could not be examined (%s). Nothing was changed." % exc
        if plan.refusal is None and plan.state == "running" and not self.options.skip_backup:
            plan.refusal = self._backup_folder_problem()
        return plan

    def _backup_folder_problem(self):
        directory = self.options.backup_dir
        if directory is None:
            return "No folder was given for the settings backup (and skipping it was not requested)."
        try:
            os.makedirs(directory, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=directory, prefix=".ftflash-can-write-"):
                pass
        except OSError as exc:
            return "The settings backup cannot be written to %s (%s)." % (directory, exc.strerror or exc)
        return None

    def _unsuitable_file(self):
        """Reasons to decline a firmware file without even talking to the unit."""
        fw = self.firmware
        if fw.fw_can or any(m.dev == bootmap.CAN for m in fw.files):
            return ("%s is firmware for a module on the CAN network (%s), not for the ECU itself. Updating CAN "
                    "modules is not implemented." % (os.path.basename(fw.path or "This file"), fw.name or "unnamed"))
        if fw.product_id not in SUPPORTED_PRODUCTS:
            return ("This firmware file is for the %s. Only the FT550 and FT550 LITE update procedure has been "
                    "rehearsed; other models are refused rather than guessed at." % product_name(fw.product_id))
        if not 0 < fw.version <= 0xFFFF:
            return "The file's version number (%d) does not fit the unit's 16-bit version field." % fw.version
        if fw.serial:
            return ("This firmware file is tied to one unit (serial %s). FT Manager takes extra steps for such "
                    "files, before and after the restart, that ftflash does not implement." % fw.serial)
        return None

    def _language(self, unit_code):
        """Which display language to install: the unit's own, or the requested one if it has none."""
        asked = self.options.language.upper() if self.options.language else None
        if asked is not None and asked not in LANGUAGE_CODES.values():
            raise Refused("Unknown language %r; use PT, EN or ES." % self.options.language)
        unit = LANGUAGE_CODES.get(unit_code)
        if unit and asked and asked != unit:
            raise Refused("The unit is set to %s; installing %s instead is not supported (FT Manager always "
                          "installs the unit's own language)." % (unit, asked))
        if not (unit or asked):
            raise Refused("The unit does not report a valid language setting (%r). Say which display language "
                          "to install: PT, EN or ES." % unit_code)
        return unit or asked

    def _select(self, language, usb):
        """The images FT Manager lists for this unit: right language, right USB bridge type."""
        chosen = []
        for m in self.firmware.files:
            if m.dev == USB and usb is not None and (
                    (m.ci == ARM and usb.processor != model.USB_ARM) or
                    (m.ci == ARM_LPC5514 and usb.processor != model.USB_ARM_LPC5514)):
                continue
            if language in m.language:
                chosen.append(m)
        return chosen

    @staticmethod
    def _writable_bridge_image(m, usb):
        """FT Manager only ever writes ARM-type bridge images, and only to a matching bridge."""
        return usb is not None and ((m.ci == ARM and usb.processor == model.USB_ARM) or
                                    (m.ci == ARM_LPC5514 and usb.processor == model.USB_ARM_LPC5514))

    def _check_images(self, images):
        for m in images:
            if not m.contiguous:
                return "Image %r does not cover one continuous address range; refusing to guess." % m.name
            if m.dev in (ECU, DASH) and m.ci not in (PPC5644A, PPC5645S):
                return ("Image %r is for a %s processor; only PowerPC engine/display processors are supported."
                        % (m.name, bootmap.CI_NAMES[m.ci] if m.ci < len(bootmap.CI_NAMES) else m.ci))
            if m.dev in (ECU, DASH) and m.crc32_block is None:
                return "Image %r has no checksum block." % m.name
            if m.dev not in (ECU, DASH, USB):
                return "Image %r is for a device on the CAN network, not for the ECU itself." % m.name
        return None

    def _factory_reset_question(self, reasons):
        """(refusal, note): FT Manager would wipe the maps for these reasons; decline unless allowed."""
        if not reasons:
            return None, None
        text = "; ".join(reasons)
        if not self.options.allow_factory_reset:
            return ("FT Manager resets the unit to factory defaults in this situation, which erases all maps: %s. "
                    "Refusing unless a factory reset is explicitly allowed." % text), None
        return None, "The unit will be reset to factory defaults (maps erased): " + text

    def _plan_running(self, plan):
        fw, status, usb, opt = self.firmware, plan.status, plan.usb, self.options
        plan.state = "running"
        if status.product_id != fw.product_id:
            plan.refusal = ("This firmware is for the %s but the connected unit is an %s."
                            % (product_name(fw.product_id), product_name(status.product_id)))
            return
        has_display_images = any(m.dev == DASH for m in fw.files)
        if status.boot_ecu < MIN_BOOT_VERSION or (has_display_images and status.boot_ui < MIN_BOOT_VERSION):
            plan.refusal = ("The unit's bootloaders (engine %s, display %s) are older than 1.60. That update path "
                            "has not been rehearsed; use FT Manager for this unit."
                            % (model.version_text(status.boot_ecu), model.version_text(status.boot_ui)))
            return
        if status.version == fw.version and not opt.reinstall:
            plan.refusal = "The unit already runs %s. Nothing to do." % model.version_text(fw.version)
            return
        reasons = []
        if status.version > fw.version:
            reasons.append("the unit runs a newer version (%s) than this file (%s)"
                           % (model.version_text(status.version), model.version_text(fw.version)))
        if status.compat in BETA_COMPAT_VERSIONS:
            reasons.append("the unit runs beta firmware (compatibility version %d)" % status.compat)
        if fw.product_var != status.product_var:
            reasons.append("the unit is product variant %d and the file is for variant %d"
                           % (status.product_var, fw.product_var))
        plan.refusal, note = self._factory_reset_question(reasons)
        if plan.refusal:
            return
        if note:
            plan.factory_reset = True
            plan.notes.append(note)
        plan.map_slots = map_slot_count(status)
        plan.active_map = self._active_map()
        if not plan.factory_reset:
            plan.refusal = self._map_slot_problem(plan)
            if plan.refusal:
                return
            if plan.map_slots > CURRENT_MAP_SLOTS:
                beyond = "slot 4" if plan.map_slots == 4 else "slots 4 and 5"
                plan.notes.append("This unit has %d map slots; by FT Manager's rules current firmware has %d. Maps "
                                  "stored in %s will not be selectable after the update. If you need one of them, "
                                  "copy it to slot 1, 2 or 3 on the unit before updating."
                                  % (plan.map_slots, CURRENT_MAP_SLOTS, beyond))
        try:
            plan.language = self._language(status.language)
        except Refused as exc:
            plan.refusal = str(exc)
            return
        if any(m.dev == USB for m in fw.files):
            if usb is None:
                plan.refusal = "The USB bridge chip did not answer its status request."
                return
            if usb.version > 200 and usb.voltage < LOW_USB_VOLTAGE and not opt.allow_low_usb_voltage:
                plan.refusal = ("USB voltage at the unit is low (%.1f V; FT Manager warns below %.1f V). Use a "
                                "short cable directly on the computer, or explicitly accept the low voltage."
                                % (usb.voltage, LOW_USB_VOLTAGE))
                return
        plan.selected = self._select(plan.language, usb)
        plan.refusal = self._check_images(plan.selected)
        boot = {ECU: status.boot_ecu, DASH: status.boot_ui}
        bridge_updater_runs = False
        for m in plan.selected:
            if m.dev == USB:
                if not self._writable_bridge_image(m, usb):
                    action = "left alone (FT Manager does not write this bridge type)"
                elif usb.version >= m.version and not bridge_updater_runs:
                    action = "skip: USB bridge already at %s" % model.version_text(usb.version)
                else:
                    action = "update USB bridge %s to %s" % ("bootloader" if m.boot_updater else "firmware",
                                                             model.version_text(m.version))
                    bridge_updater_runs = bridge_updater_runs or m.boot_updater
            elif m.boot_updater:
                current = boot[m.dev]
                action = ("skip: bootloader already at %s" % model.version_text(current) if current >= m.version
                          else "update bootloader %s to %s" % (model.version_text(current), model.version_text(m.version)))
            else:
                action = "update to %s" % model.version_text(m.version)
            plan.images.append((m.name, action))

    def _active_map(self):
        """The map slot in use (counted from 0) as the running firmware reports it; None if it does not."""
        dev = self.device
        payload = dev.listen_for_realtime(REALTIME_LISTEN_S)
        if payload is None:
            # e.g. an earlier session ended while the broadcast was switched off for its backup;
            # FT Manager sends this same request after every backup of its own
            dev.set_enable_broadcast(True)
            payload = dev.listen_for_realtime(REALTIME_LISTEN_S)
        slot = model.active_map_slot(payload) if payload is not None else None
        return slot if slot is not None and slot < 5 else None

    def _map_slot_problem(self, plan):
        """FT Manager moves a map that is in use in slot 4 or 5 before updating; we cannot, so we decline."""
        why = ("Current firmware has only %d map slots, so before updating FT Manager moves a map that is in use "
               "in slot 4 or 5 into one of the first three. ftflash cannot rewrite maps." % CURRENT_MAP_SLOTS)
        if plan.active_map is not None and plan.active_map >= CURRENT_MAP_SLOTS:
            return ("The map in use is in slot %d. %s On the unit, copy that map to slot 1, 2 or 3 and select it "
                    "there (or do this update with FT Manager), then try again." % (plan.active_map + 1, why))
        if plan.active_map is None and plan.map_slots > CURRENT_MAP_SLOTS and not self.options.active_map_checked:
            return ("This unit has %d map slots and did not report which one is in use. %s Check on the unit's "
                    "screen that the map in use is in slot 1, 2 or 3, then say so when starting the update "
                    "(--active-map-checked)." % (plan.map_slots, why))
        return None

    def _wait_for_updaters(self, known=None):
        """Ask each processor whether it is rewriting its bootloader, and wait while any says so.

        Returns the status replies of the processors that answered. Raises Refused if a
        rewrite is still being reported after UPDATER_PATIENCE_S.
        """
        dev = self.device
        answered = dict(known or {})
        for chip in (ECU, DASH, USB):
            if chip not in answered:
                status = dev.get_status_info(chip, attempts=2)
                if status is not None:
                    answered[chip] = status
        deadline = self.clock.now() + UPDATER_PATIENCE_S
        last_heard = {chip: self.clock.now() for chip in answered}
        while any(s.updater_state in UPDATER_ACTIVE for s in answered.values()):
            busy = ", ".join(bootmap.DEVICE_NAMES[c] for c, s in answered.items() if s.updater_state in UPDATER_ACTIVE)
            if self.clock.now() >= deadline:
                raise Refused("A bootloader update is still running on %s. Leave the unit powered and connected "
                              "and try again in a few minutes. Do not switch it off." % busy)
            self.ui.note("Bootloader update in progress on %s; waiting for it to finish" % busy)
            self.clock.sleep(1.0)
            for chip in list(answered):
                fresh = dev.get_status_info(chip, attempts=2)
                if fresh is not None:
                    answered[chip] = fresh
                    last_heard[chip] = self.clock.now()
                elif (answered[chip].updater_state not in UPDATER_ACTIVE or
                      self.clock.now() - last_heard[chip] >= UPDATER_QUIET_MEANS_DONE_S):
                    # FT Manager takes a few unanswered status requests after its wait as "finished"
                    del answered[chip]
        return answered

    def _settle_before_reset(self):
        """Hold back the first reset until the unit has been watched for RESET_QUARANTINE_S.

        A processor that is rewriting its bootloader must not be reset, and whether it answers
        while it does so is not known. The engine firmware answering says nothing about the
        other two processors either. So: keep asking all three, wait while any reports a
        rewrite, and in any case let the time pass that a rewrite begun before we came would need.
        """
        told = False
        while True:
            self._wait_for_updaters()
            remaining = self._first_contact + RESET_QUARANTINE_S - self.clock.now()
            if remaining <= 0:
                return
            if not told:
                self.ui.stage("Making sure no processor is rewriting its bootloader")
                told = True
            self.clock.sleep(min(1.0, remaining))

    def _plan_stopped(self, plan):
        """The normal firmware has not answered. Work out why without disturbing anything."""
        dev = self.device
        try:
            answered = self._wait_for_updaters({ECU: plan.status} if plan.status is not None else None)
        except Refused as exc:
            plan.state, plan.refusal = "updater-active", str(exc)
            return
        if is_firmware(answered.get(ECU)):
            self._plan_late_starter(plan, answered[ECU])
            return
        failed = [(chip, s) for chip, s in answered.items() if not is_firmware(s) and s.updater_state in UPDATER_FAILED]
        if failed:
            chip, status = failed[0]
            plan.state = "updater-failed"
            plan.refusal = ("The %s processor is running a bootloader-update program that ended with '%s'. ftflash "
                            "knows no safe way on from there and will not reset it. Leave the unit powered and "
                            "get help from FuelTech (or FT Manager) before doing anything else."
                            % (bootmap.DEVICE_NAMES[chip], model.UPDATER_STATE_NAMES.get(status.updater_state)))
            return
        resuming = "The unit is in update mode (an earlier update did not finish); resuming."
        info = dev.boot_get_id(ECU)
        if info is not None:
            plan.state = "bootloader"
            plan.notes.append(resuming)
            self._plan_resume(plan, info)
        elif dev.boot_get_id(DASH) is not None:
            plan.state = "bootloader"
            plan.notes.append(resuming)
        elif dev.boot_get_id(USB) is not None or _finished_updater(answered.get(USB)):
            plan.state = "bridge"
            plan.notes.append("The USB bridge has no working firmware (an earlier update did not finish). It is "
                              "repaired first.")
        elif any(_finished_updater(s) for s in answered.values()):
            plan.state = "updater-finished"
            plan.notes.append("The unit is running a finished bootloader-update program; resuming the update.")
        else:
            plan.state = "silent"
            if not self.options.force_recover:
                plan.refusal = ("The ECU does not answer: neither its firmware nor a bootloader. Is the ignition on "
                                "(12 V at the ECU)? The USB cable alone does not power it. If it is powered and an "
                                "update was interrupted, recovery can be forced.")
                return
            # before forcing anything, give firmware that is merely slow to start the time it may need
            late = dev.wait_for_firmware(SILENT_UNIT_PATIENCE_S)
            if is_firmware(late):
                self._plan_late_starter(plan, late)
            else:
                plan.notes.append("Nothing answers. Trying to bring the unit into update mode, as requested.")

    def _plan_late_starter(self, plan, status):
        """The firmware did answer in the end (it was still starting, say): an ordinary running unit."""
        plan.status = status
        if plan.usb is None:
            plan.usb = self.device.boot_get_usb_status()
        self._plan_running(plan)

    def _resume_checks(self, info):
        """What the engine bootloader's identity says about resuming with this file.

        Returns (objection, factory reset?, note). The bootloader still reports the version the
        unit was on before the interrupted update, so a downgrade is recognised here as well.
        """
        fw = self.firmware
        if info.boot_version < MIN_BOOT_VERSION:
            return ("The engine bootloader (%s) is older than 1.60; that update path has not been rehearsed. Use FT "
                    "Manager for this unit." % model.version_text(info.boot_version)), False, None
        if info.product_id != fw.product_id:
            return ("The unit's bootloader says it is an %s, but this firmware is for the %s."
                    % (product_name(info.product_id), product_name(fw.product_id))), False, None
        reasons = []
        if info.version_main > fw.version:
            reasons.append("the unit was on a newer version (%s) than this file (%s)"
                           % (model.version_text(info.version_main), model.version_text(fw.version)))
        if info.product_var != fw.product_var:
            reasons.append("the unit is product variant %d and the file is for variant %d"
                           % (info.product_var, fw.product_var))
        objection, note = self._factory_reset_question(reasons)
        return objection, note is not None, note

    def _plan_resume(self, plan, info):
        """A unit found in update mode whose engine bootloader identified itself: check before touching."""
        plan.boot_info = info
        plan.refusal, plan.factory_reset, note = self._resume_checks(info)
        if plan.refusal:
            return
        if note:
            plan.notes.append(note)
        try:
            plan.language = self._language(info.language)
        except Refused as exc:
            plan.refusal = str(exc)
            return
        plan.selected = self._select(plan.language, plan.usb)
        plan.refusal = self._check_images(plan.selected)

    # ---- the update --------------------------------------------------------------------------

    def run(self, confirmed=None):
        """Update the unit. ``confirmed``: the plan the owner was shown and agreed to, if any."""
        try:
            return self._run(confirmed)
        except DeviceError as exc:
            # the places where more can be said about the unit's state handle this themselves
            if not self._changed:
                raise UpdateError("Communication with the unit failed (%s). Nothing was changed." % exc)
            raise UpdateError("Communication with the unit failed (%s). Whatever was being written is incomplete "
                              "and the unit is most likely still in update mode. Check the cable and that the unit "
                              "has power, then run the update again to resume. If a bootloader rewrite had just "
                              "been announced, leave the unit powered for a minute first." % exc)

    def _run(self, confirmed):
        plan = self.plan()
        if plan.refusal:
            raise Refused(plan.refusal)
        if confirmed is not None:
            difference = plan_difference(confirmed, plan)
            if difference:
                raise Refused("The unit is not in the condition it was in when the update was confirmed (changed: "
                              "%s). Nothing was changed; start again." % difference)
        report = self.report
        running = plan.state == "running"
        report.before = plan.status if running else None
        report.factory_reset = plan.factory_reset
        report.recovery = not running
        for text in plan.notes:
            self.ui.warn(text)
        dev = self.device
        if running and not self.options.skip_backup:
            report.backup_path = self._backup(plan.status)
        self._settle_before_reset()
        self._changed = True
        if plan.state == "bridge" and self._repair_bridge():
            return report
        self.ui.stage("Entering update mode")
        problem = self._pins(True, True, True, False)
        if problem and running:
            raise UpdateError("Could not switch the ECU into update mode (%s). Nothing was written. If the unit "
                              "shows its update screen, unplug the USB cable and switch the ignition off and on: "
                              "it then starts the firmware it has." % problem)
        if problem:
            raise UpdateError("Could not switch the ECU into update mode (%s). Nothing was written in this run. Do "
                              "not switch the unit off; check the cable and run the update again." % problem)
        if running:
            language, selected, factory_reset = plan.language, plan.selected, plan.factory_reset
        else:
            language, selected, factory_reset = self._resume_selection(plan.usb)
        report.language, report.factory_reset = language, factory_reset

        already = {name for name, _ in report.images}
        for m in selected:
            if m.dev == USB and m.name not in already:
                current = dev.boot_get_usb_status()
                if current is None:
                    # FT Manager decides from this reply whether the image is written at all, and
                    # writes nothing without it.
                    self._stop_before_processors(
                        "The USB bridge did not answer its status request (%s), so it cannot be told whether %s "
                        "has to be written. Like FT Manager, ftflash writes no bridge image without that answer."
                        % (dev.last_error, m.name))
                if self._writable_bridge_image(m, current):
                    self._attempts(m, lambda m=m, current=current: self._flash_bridge(m, current, report.recovery))
                else:
                    self._outcome(m, "skipped: FT Manager does not write this bridge type")

        info, problem = self._engine_identity()
        if info is None:
            self.clock.sleep(1.0)
            info, problem = self._engine_identity()
        if info is None:
            self._stop_before_processors("The engine processor does not identify itself in update mode (%s)."
                                         % problem)
        if info.product_id != self.firmware.product_id:
            self._stop_before_processors("The unit's bootloader says it is an %s, but this firmware is for the %s."
                                         % (product_name(info.product_id), product_name(self.firmware.product_id)))

        for m in selected:
            if m.dev != USB:
                self._attempts(m, lambda m=m: self._flash_processor(m))

        self.ui.stage("Writing the version number")
        if not dev.boot_set_version(self.firmware.version, info.language, can=self.firmware.fw_can):
            raise UpdateError("All images were written but the version number could not be stored (%s). The unit "
                              "is still in update mode; run the update again." % dev.last_error)
        if factory_reset:
            self.ui.stage("Marking the unit for factory reset")
            if not dev.boot_factory_reset():
                raise UpdateError("The factory-reset request could not be stored (%s). The unit is still in "
                                  "update mode; run the update again." % dev.last_error)
        self.ui.stage("Restarting the ECU")
        problem = self._pins(True, False, False, False)
        if problem:
            raise UpdateError("Everything was written and verified, but the restart command was not confirmed (%s). "
                              "Unplug the USB cable and switch the ignition off and on; the unit then starts the "
                              "new firmware. Check it with 'ftflash probe'." % problem)
        self.ui.stage("Waiting for the new firmware to start")
        # Every image was verified by the unit while it was written. Like FT Manager, do not turn
        # a slow first start or an unexpected status into a failure; say what to check instead.
        report.after = dev.wait_for_firmware(SILENT_UNIT_PATIENCE_S, at_least_s=2.2 if factory_reset else 0.0)
        if report.after is None:
            self._remark("All images were written and verified and the unit was restarted, but its firmware has "
                         "not answered yet (waited 60 s). It may still be starting; check it with 'ftflash probe'.")
        elif report.after.version != self.firmware.version:
            self._remark("The unit restarted and reports version %s where %s was expected. Check it with "
                         "'ftflash probe'." % (model.version_text(report.after.version),
                                               model.version_text(self.firmware.version)))
        return report

    def _remark(self, text):
        self.report.notes.append(text)
        self.ui.warn(text)

    def _engine_identity(self):
        """(identity, None) of the engine bootloader, or (None, why not): silent or not decodable."""
        try:
            info = self.device.boot_get_id(ECU)
        except DeviceError as exc:
            return None, str(exc)
        return info, None if info is not None else self.device.last_error

    def _written(self):
        return [name for name, what in self.report.images if what.startswith("written")]

    def _bridge_left_with_updater(self):
        """The bridge bootloader-updater image written in this run, if no bridge firmware was written after it."""
        last = None
        for m in self.firmware.files:
            if m.dev == USB and m.name in self._written():
                last = m
        return last if last is not None and last.boot_updater else None

    def _stop_before_processors(self, problem):
        """Stop at a point where this run has written nothing to the engine or display processor.

        A unit that was running when we started is restarted into the firmware it still has
        (FT Manager would leave it sitting in update mode). A unit that was found in update mode
        may have no complete firmware, so it is left there.
        """
        written = self._written()
        if written:
            problem += " Already written in this run: %s." % ", ".join(written)
        if self.report.recovery:
            raise UpdateError(problem + " The unit is still in update mode; run the update again to resume.")
        unconfirmed = self._pins(True, False, False, False)
        bridge = self._bridge_left_with_updater()
        if bridge is not None:
            ending = (" The USB bridge was left running its bootloader-update program (%s is in, its firmware is "
                      "not yet): run the update again to finish that." % bridge.name)
            if unconfirmed is None:
                raise UpdateError(problem + " The engine and display processors were not changed and have been "
                                  "started again with the firmware they had." + ending)
        else:
            ending = ""
            if unconfirmed is None:
                raise UpdateError(problem + " Nothing was changed on the engine or display processor; the unit was "
                                  "restarted normally.")
        raise UpdateError(problem + " Nothing was changed on the engine or display processor, but the restart "
                          "command was not confirmed (%s): unplug the USB cable and switch the ignition off and on."
                          % unconfirmed + ending)

    def _pins(self, reset, ecu, dash, usb):
        """Change the boot pins. None if the unit confirmed it, otherwise why it did not."""
        try:
            if self.device.boot_enter_state(reset, ecu, dash, usb):
                return None
        except DeviceError as exc:          # the USB link itself is gone
            return str(exc)
        return self.device.last_error or "no reply"

    def _resume_selection(self, usb):
        """Resuming, now in update mode: learn language and product from the engine bootloader and check
        them before any write. Returns (language, images, factory reset?)."""
        still = " Nothing was written in this run; the unit is still in update mode."
        info, problem = self._engine_identity()
        if info is None:
            raise UpdateError("The engine processor does not identify itself in update mode (%s).%s" % (problem, still))
        objection, factory_reset, note = self._resume_checks(info)
        if objection:
            raise UpdateError(objection + still)
        if note and not self.report.factory_reset:
            self.ui.warn(note)
        try:
            language = self._language(info.language)
        except Refused as exc:
            raise UpdateError(str(exc) + still)
        selected = self._select(language, usb)
        problem = self._check_images(selected)
        if problem:
            raise UpdateError(problem + still)
        return language, selected, factory_reset

    def _outcome(self, m, what):
        self.report.images.append((m.name, what))
        if what.startswith("skipped"):
            self.ui.note("%s: %s" % (m.name, what[len("skipped: "):]))

    def _attempts(self, m, action):
        """FT Manager offers to repeat a failed image twice; we simply do.

        Not once its bootloader-update program has been started, though: writing the image again
        begins with resetting a processor that may be in the middle of its rewrite.
        """
        for attempt in range(1, IMAGE_ATTEMPTS + 1):
            self.ui.stage(m.name if attempt == 1 else "%s (attempt %d of %d)" % (m.name, attempt, IMAGE_ATTEMPTS))
            try:
                self._outcome(m, action())
                return
            except _Fatal:
                raise
            except (DeviceError, UpdateError) as exc:
                if self._rewrite_started == m.name:
                    raise UpdateError("%s: %s. Its bootloader-update program had been started, so nothing more was "
                                      "sent: leave the unit powered for a minute before doing anything else, then "
                                      "run the update again." % (m.name, exc))
                if attempt == IMAGE_ATTEMPTS:
                    raise UpdateError("%s could not be written after %d attempts: %s. The unit is most likely still "
                                      "in update mode, with its new firmware not started; check the cable and that "
                                      "the unit has power, then run the update again to resume."
                                      % (m.name, IMAGE_ATTEMPTS, exc))
                self.ui.warn("%s failed (%s); trying again" % (m.name, exc))

    # ---- backup ----------------------------------------------------------------------------

    def _backup(self, status):
        return save_settings_backup(self.device, status, self.options.backup_dir, self.ui, self.timestamp)

    # ---- one engine/display image --------------------------------------------------------------

    def _flash_processor(self, m):
        dev = self.device
        self.clock.sleep(m.start_delay / 1000.0)
        info = dev.boot_get_id(m.dev)
        if info is None:
            raise DeviceError("%s processor does not answer in update mode" % bootmap.DEVICE_NAMES[m.dev])
        if m.boot_updater and info.boot_version >= m.version:
            return "skipped: bootloader already at %s" % model.version_text(info.boot_version)
        if info.ci not in (PPC5644A, PPC5645S) or info.boot_version < MIN_BOOT_VERSION:
            raise _Fatal("%s reports processor type %d with bootloader %s; that combination has not been rehearsed. "
                         "Stopped before writing it." % (bootmap.DEVICE_NAMES[m.dev], info.ci,
                                                         model.version_text(info.boot_version)))
        if info.ci != m.ci:
            raise _Fatal("Image %r is built for %s but the %s processor reports %s. Stopped before writing it."
                         % (m.name, bootmap.CI_NAMES[m.ci], bootmap.DEVICE_NAMES[m.dev], bootmap.CI_NAMES[info.ci]))
        slot = bootmap.crc_index(info.ci, info.boot_version)
        if m.end > slot + 1024:
            raise _Fatal("Image %r ends beyond the checksum slot of this processor." % m.name)

        def shown(process, label):
            def callback(total, done, _stage):
                self.ui.progress(done, total, "%s: %s" % (m.name, label))
                dev.boot_set_progress(m.dev, process, percent(done, total))
                self.clock.sleep(0.001)
            return callback

        dev.boot_erase(m.dev, info.ci, m.start, slot + 1024, progress=shown(PROCESS_ERASE, "erasing"))
        dev.boot_write_compare_elf(m.dev, info.ci, m.start, m.data, progress=shown(PROCESS_WRITE, "writing"))
        dev.boot_write_crc(m.dev, info.ci, slot, m.crc32_block)
        if not m.boot_updater:
            inverted = m.dev == DASH or info.ft_class == model.FT450_CLASS
            expected = m.crc32_inv if inverted else m.crc32
            got = dev.boot_calc_range_crc(m.dev, info.ci, m.start, m.end)
            if got != expected:
                raise DeviceError("checksum after writing is %s, expected %d" % (got, expected))
        self.clock.sleep(m.end_delay / 1000.0)
        if not m.boot_updater:
            return "written"
        self._run_processor_updater(m, info)
        # FT Manager takes the rewrite on trust. Look, and say so if the bootloader is still the old one.
        after = dev.boot_get_id(m.dev)
        if after is not None and after.boot_version < m.version:
            self._remark("%s: the %s bootloader still reports %s after its update program ran (%s was expected). "
                         "The update goes on with the bootloader it has, as it would with FT Manager."
                         % (m.name, bootmap.DEVICE_NAMES[m.dev], model.version_text(after.boot_version),
                            model.version_text(m.version)))
            return "written, but the bootloader still reports %s" % model.version_text(after.boot_version)
        return "written"

    def _start_updater(self, reset, ecu, dash, usb, watch):
        """Send the pin change that starts a bootloader-update program, once.

        Returns True if the bridge confirmed it. Without the confirmation the request may have
        been carried out all the same, and a processor that has started its update program must
        not be reset again. Sending the request a second time is therefore only done on evidence
        that the first changed nothing: the processor still answers as a bootloader. Returns
        False if it does not (the program is taken to be running, unconfirmed).
        """
        dev, name = self.device, bootmap.DEVICE_NAMES[watch]
        for _ in range(2):
            if dev.boot_enter_state(reset, ecu, dash, usb, attempts=1):
                return True
            if dev.get_status_info(watch, attempts=2) is not None:
                self.ui.note("Pin change was not confirmed but the %s updater is running" % name)
                return False
            if dev.boot_get_id(watch, attempts=3) is None:
                self.ui.note("Pin change was not confirmed; the %s processor has left its bootloader" % name)
                return False
        raise _Fatal("Could not start the bootloader update on %s (%s): its bootloader still answers. The unit is "
                     "still in update mode; run the update again." % (name, dev.last_error))

    def _run_processor_updater(self, m, info):
        """Let a freshly written bootloader-updater program run, then come back to update mode."""
        name = bootmap.DEVICE_NAMES[m.dev]
        self.ui.stage("%s: the processor is rewriting its bootloader - do not switch off" % m.name)
        self._rewrite_started = m.name
        if info.ci == PPC5645S and info.ft_class != model.FT450_CLASS:
            if self._start_updater(True, False, False, False, m.dev):
                # FT Manager sends this request twice, 2.15 s apart. Only after a confirmed first
                # one does the second still come at that distance; later it could hit the rewrite.
                self._start_updater(True, False, False, False, m.dev)
        else:
            self._start_updater(True, False, True, False, m.dev)
        for tick in range(100):                                     # FT Manager: "Wait BootUpdater", 10 s
            self.ui.progress(tick + 1, 100, "%s: waiting for the bootloader update" % m.name)
            self.clock.sleep(0.1)
        self._await_updater(m.dev, silence_means_done=True)
        if not self.device.boot_enter_state(True, True, True, False):
            raise _Fatal("The %s bootloader was updated, but the unit could not be put back into update mode (%s). "
                         "Run the update again to continue." % (name, self.device.last_error))

    def _await_updater(self, chip, silence_means_done):
        name = bootmap.DEVICE_NAMES[chip]
        deadline = self.clock.now() + UPDATER_PATIENCE_S
        silent = 0
        while True:
            status = self.device.get_status_info(chip)
            if status is None:
                silent += 1
                if silence_means_done and silent > 5:
                    return          # FT Manager carries on here (sooner); 36 s have passed without a word
            else:
                silent = 0          # only unbroken silence counts: a rewrite that still reports is not over
                state = status.updater_state
                if state == model.UPDATER_FINISHED_SUCCESS:
                    self.clock.sleep(0.05)      # FT Manager's poll loop pauses once more before it moves on
                    return
                if state not in UPDATER_ACTIVE:
                    raise _Fatal("The %s bootloader update reported '%s'. The unit was left as it is; do not "
                                 "switch it off, and run the update again."
                                 % (name, model.UPDATER_STATE_NAMES.get(state, state)))
            if self.clock.now() >= deadline:
                raise _Fatal("The %s bootloader update did not report completion within %d minutes. The unit was "
                             "left as it is. Do not switch it off; wait, then run the update again."
                             % (name, UPDATER_PATIENCE_S // 60))
            self.clock.sleep(0.05)

    # ---- the USB bridge ----------------------------------------------------------------------------

    def _repair_bridge(self):
        """The bridge has no working firmware: write its images, then see what is behind it.

        Returns True if the unit's own firmware answers behind the repaired bridge. Nothing
        about that firmware has been looked at, backed up or confirmed, so the run ends there
        and the update proper is left to a run of its own. Returns False if the processors are
        waiting in update mode: the interrupted update goes on.
        """
        dev, fw, report = self.device, self.firmware, self.report
        self.ui.stage("Repairing the USB bridge")
        entered = False
        info = dev.boot_get_id(USB, attempts=3)
        if info is None:
            # It runs a finished bootloader-update program. This is the request FT Manager sends next
            # at that point: bridge into its bootloader, nothing reset.
            problem = self._pins(False, True, True, True)
            if problem:
                raise UpdateError("The USB bridge could not be put into its bootloader (%s). Nothing was written."
                                  % problem)
            entered = True
            info = dev.boot_get_id(USB)
        objection = None
        if info is None:
            objection = "The USB bridge does not identify itself in its bootloader."
        elif info.product_id != fw.product_id:
            objection = ("The USB bridge says this unit is an %s, but this firmware is for the %s."
                         % (product_name(info.product_id), product_name(fw.product_id)))
        if objection:
            if entered:
                self._pins(False, True, True, False)        # back to the program it was running
            raise UpdateError(objection + " Nothing was written.")
        for m in fw.files:
            if m.dev != USB:
                continue
            current = dev.boot_get_usb_status()
            if current is not None and not self._writable_bridge_image(m, current):
                self._outcome(m, "skipped: FT Manager does not write this bridge type")
                continue
            self._attempts(m, lambda m=m, current=current: self._flash_bridge(m, current, True, True))
        status = dev.get_status_info(ECU)
        if not is_firmware(status):
            return False
        # The engine and display run their firmware; the bridge routine has left their boot pins
        # set. FT Manager's ordinary restart releases them.
        self.ui.stage("Restarting the ECU")
        problem = self._pins(True, False, False, False)
        report.finished = False
        self._remark("The USB bridge was repaired (%s). The unit's own firmware was not touched: run the update "
                     "again to install it." % ", ".join("%s: %s" % entry for entry in report.images))
        if problem:
            self._remark("The restart after the repair was not confirmed (%s): unplug the USB cable and switch the "
                         "ignition off and on before running the update again." % problem)
        else:
            report.after = dev.wait_for_firmware(SILENT_UNIT_PATIENCE_S)
        return True

    def _flash_bridge(self, m, usb, recovery, stuck=False):
        """``usb`` is the bridge's status reply; None only for a bridge being repaired in its bootloader."""
        dev = self.device
        self.clock.sleep(m.start_delay / 1000.0)
        info = dev.boot_get_id(USB)
        if usb is None:
            if info is None:
                raise _Fatal("The USB bridge neither reports its status nor identifies itself in its bootloader, "
                             "so %s was not written. The unit was left as it is." % m.name)
            if info.ci != m.ci:
                return "skipped: not for this bridge's processor"
        if info is None and usb is not None and usb.version >= m.version:
            if recovery:
                dev.boot_enter_state(False, True, True, False)
            return "skipped: USB bridge already at %s" % model.version_text(usb.version)
        self.clock.sleep(m.start_delay / 1000.0)
        with_reset = m.ci == ARM_LPC5514
        if not dev.boot_enter_state(with_reset, True, True, True):
            raise DeviceError("could not put the USB bridge into its bootloader (%s)" % dev.last_error)
        label = lambda text: (lambda total, done, _stage: self.ui.progress(done, total, "%s: %s" % (m.name, text)))
        dev.boot_erase(USB, m.ci, m.start, m.end, progress=label("erasing"))
        dev.boot_write_elf_checked(USB, m.ci, m.start, m.data, progress=label("writing"))
        slot = bootmap.crc_index(m.ci, 0)
        if not dev.boot_write_memory(USB, m.ci, INTERNAL_FLASH, slot, bytes([m.crc16 >> 8, m.crc16 & 0xFF])):
            raise DeviceError("could not store the USB bridge checksum (%s)" % dev.last_error)
        got = dev.boot_calc_range_crc(USB, m.ci, m.start, m.end)
        if got != m.crc16:
            raise DeviceError("USB bridge checksum after writing is %s, expected %d" % (got, m.crc16))
        if m.boot_updater:
            self.ui.stage("%s: the USB bridge is rewriting its bootloader - do not unplug or switch off" % m.name)
            self._rewrite_started = m.name
            self._start_updater(False, True, True, False, USB)
            for tick in range(100):                                 # FT Manager waits 2.5 s here
                self.ui.progress(tick + 1, 100, "%s: waiting for the bootloader update" % m.name)
                self.clock.sleep(0.025)
            self._await_updater(USB, silence_means_done=False)
            if not dev.boot_enter_state(False, True, True, True):
                raise _Fatal("The USB bridge bootloader was updated, but the bridge could not be put back into its "
                             "bootloader (%s). Run the update again to continue." % dev.last_error)
        dev.boot_enter_state(with_reset, True, True, False)
        self.clock.sleep(m.end_delay / 1000.0)
        if m.ci == ARM and m.boot_updater:
            alive = dev.get_status_info(USB) is not None
        elif m.ci == ARM_LPC5514 and not m.boot_updater:
            alive = dev.boot_get_usb_status() is not None
        else:
            alive = dev.boot_get_id(ECU) is not None
            if not alive and stuck:
                # A bridge that came up without firmware may have processors behind it that run their
                # firmware rather than wait in update mode: then only the bridge itself can answer.
                now = dev.boot_get_usb_status()
                alive = now is not None and now.version >= m.version
        if not alive:
            raise DeviceError("the USB bridge did not come back properly after writing %s" % m.name)
        return "written"
