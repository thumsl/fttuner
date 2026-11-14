"""The update procedure, rehearsed end to end against the virtual ECU.

The order of requests expected here was written out by hand from FT Manager's updater
(the decompiled update form, see docs/UPDATE-SEQUENCE.md), not derived from ftflash.
ftflash's own additions are the opening, up to the first pin change (one status request, one
bridge status request, a raw read of the settings memory where FT Manager decodes and saves
each map slot, then status requests to all three processors for as long as the unit is being
watched for a bootloader rewrite, which FT Manager does not look for), and one identify
request after each engine/display bootloader updater to see whether the bootloader changed.
"""
import os
import shutil
import tempfile
import unittest

from ftflash import ftfw, packet
from ftflash.clock import VirtualClock
from ftflash.device import Device
from ftflash.sim.ecu import SimTransport, VirtualEcu
from ftflash.updater import Options, Refused, UpdateError, Updater

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "ft550_synthetic.ftfw")

ECU, DASH, USB = 1, 2, 3

COMMAND_NAMES = {0: "status", 271: "broadcast", 768: "read", 3840: "id", 3841: "erase", 3842: "line",
                 3843: "compare", 3845: "pins", 3847: "write", 3849: "slot", 3851: "crc", 3852: "version",
                 3854: "usb-status", 3855: "progress"}
CRC_SLOT_LINE = {ECU: 0xFFC00 // 1024, DASH: 0x1FFC00 // 1024}


class Tap(SimTransport):
    """Records every request that crosses the USB link, in order."""

    def __init__(self, ecu, unplug_after=None):
        super().__init__(ecu, unplug_after)
        self.requests = []                  # (clock time, token)
        self._buffers = {}

    def write(self, endpoint, data, timeout_ms=1000):
        buffer = self._buffers.setdefault(endpoint, bytearray())
        buffer += data
        for p in packet.extract(buffer):
            self.requests.append((self.ecu.clock.now(), self.token(p)))
        super().write(endpoint, data, timeout_ms)

    @staticmethod
    def token(p):
        dev, name = p.flags & 7, COMMAND_NAMES.get(p.command, str(p.command))
        if name == "pins":
            return ("pins", p.payload[0], p.payload[2], p.payload[3], p.payload[4])
        if name == "erase":
            return ("erase", dev, int.from_bytes(p.payload, "big"))
        if name == "line":
            crc_block = dev in CRC_SLOT_LINE and int.from_bytes(p.payload[:2], "big") == CRC_SLOT_LINE[dev]
            return ("crc-block" if crc_block else "write", dev)
        if name == "progress":
            return ("progress", int.from_bytes(p.payload[:2], "big"), p.payload[2], p.payload[3])
        if name in ("usb-status", "broadcast", "read", "version"):
            return (name,)
        return (name, dev)

    def story(self, keep=lambda token: token[0] not in ("progress", "compare")):
        """Run-length encoded list of tokens: [(token, how many in a row), ...]."""
        out = []
        for _, token in self.requests:
            if not keep(token):
                continue
            if out and out[-1][0] == token:
                out[-1][1] += 1
            else:
                out.append([token, 1])
        return [(token, count) for token, count in out]


class RecordingUi:
    def __init__(self):
        self.stages, self.notes, self.warnings, self.progress_calls = [], [], [], []

    def stage(self, text):
        self.stages.append(text)

    def note(self, text):
        self.notes.append(text)

    def warn(self, text):
        self.warnings.append(text)

    def progress(self, done, total, what):
        self.progress_calls.append((done, total, what))


class UpdaterCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ftflash-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.firmware = ftfw.load(FIXTURE)

    def rig(self, unplug_after=None, **unit):
        clock = VirtualClock()
        ecu = VirtualEcu(clock, catalog=[self.firmware], **unit)
        tap = Tap(ecu, unplug_after)
        return clock, ecu, tap, Device(tap, clock=clock)

    def updater(self, clock, device, ui=None, **options):
        options.setdefault("backup_dir", self.tmp)
        return Updater(device, self.firmware, clock=clock, ui=ui, options=Options(**options),
                       timestamp=lambda: "20260101-120000")

    def image(self, name):
        return next(m for m in self.firmware.files if m.name == name)

    def assert_untouched(self, ecu, tap):
        self.assertFalse(any(token[0] in ("pins", "erase", "write", "line", "slot", "version")
                             for _, token in tap.requests), tap.story())
        self.assertEqual(ecu.chip(ECU).mode, "app")


OLD_UNIT = dict(version=50000, language=1, ecu_boot=190, dash_boot=190, usb_version=230, usb_boot=220)
CURRENT_LOADERS = dict(version=55000, language=1, ecu_boot=198, dash_boot=198, usb_version=240, usb_boot=235)


def matches(story, expected):
    """Compare a recorded story with an expectation; a count of None means 'one or more'."""
    if len(story) != len(expected):
        return False
    return all(token == want and (count is None or count == n) for (token, n), (want, count) in zip(story, expected))


def diff(story, expected):
    lines = []
    for i in range(max(len(story), len(expected))):
        got = story[i] if i < len(story) else None
        want = expected[i] if i < len(expected) else None
        ok = got is not None and want is not None and got[0] == want[0] and (want[1] is None or want[1] == got[1])
        lines.append("%s %3d  got %-34s want %s" % (" " if ok else "!", i, got, want))
    return "\n".join(lines)


def image_steps(dev, pages, checked=True):
    """Requests for one PowerPC image: identify, erase each page, write lines, checksum block, checksum."""
    steps = [(("id", dev), 1)] + [(("erase", dev, page), 1) for page in pages]
    steps += [(("write", dev), None), (("crc-block", dev), 1)]
    if checked:
        steps.append((("crc", dev), 1))
    return steps


def usb_image_steps(pages):
    """Requests for one USB bridge image once the bridge is in its bootloader."""
    return ([(("erase", USB, page), 1) for page in pages] +
            [(("write", USB), None), (("slot", USB), 1), (("crc", USB), 1)])


PREFLIGHT_AND_BACKUP = [(("status", ECU), 1), (("usb-status",), 1), (("broadcast",), 1), (("read",), 122),
                        (("broadcast",), 1)]
WATCH_ROUND = [(("status", ECU), 1), (("status", DASH), 2), (("status", USB), 2)]    # the two that stay silent: twice
FINISH = [(("version",), 1), (("pins", 1, 0, 0, 0), 1), (("status", ECU), 1)]


def split_at_first_pin_change(story):
    first = next(i for i, (token, _) in enumerate(story) if token[0] == "pins")
    return story[:first], story[first:]


class SequenceTest(UpdaterCase):
    maxDiff = None

    def test_unit_with_current_bootloaders_gets_exactly_the_requests_ft_manager_would_send(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        self.updater(clock, device).run()
        opening, story = split_at_first_pin_change(tap.story())
        self.assert_opening(opening)
        expected = [
            (("pins", 1, 1, 1, 0), 1),
            # USB bridge boot-updater and firmware: bridge already new enough, nothing written.
            # (identify goes unanswered because the bridge is not in its bootloader: 10 tries)
            (("usb-status",), 1), (("id", USB), 10),
            (("usb-status",), 1), (("id", USB), 10),
            # product check, then "Bootloader ECU": already 1.98, skipped after identifying
            (("id", ECU), 2),
            # "Bootloader Interface": skipped likewise; then "Interface EN" identifies again
            (("id", DASH), 2),
        ] + image_steps(DASH, range(0, 6))[1:] + image_steps(ECU, range(0, 5)) + FINISH
        self.assertTrue(matches(story, expected), "\n" + diff(story, expected))

    def assert_opening(self, opening):
        """Look, back up, then nothing but rounds of status requests until the first pin change."""
        self.assertEqual(opening[:len(PREFLIGHT_AND_BACKUP)], PREFLIGHT_AND_BACKUP)
        watching = opening[len(PREFLIGHT_AND_BACKUP):]
        self.assertGreaterEqual(len(watching), 2 * len(WATCH_ROUND))
        self.assertEqual(len(watching) % len(WATCH_ROUND), 0, watching)
        for start in range(0, len(watching), len(WATCH_ROUND)):
            self.assertEqual(watching[start:start + len(WATCH_ROUND)], WATCH_ROUND)

    def test_unit_with_old_bootloaders_and_old_bridge_gets_the_full_ft_manager_procedure(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.updater(clock, device).run()
        opening, story = split_at_first_pin_change(tap.story())
        self.assert_opening(opening)
        expected = [
            (("pins", 1, 1, 1, 0), 1),
            # --- USB BootUpdater (2.35 > bridge 2.30)
            (("usb-status",), 1), (("id", USB), 10),
            (("pins", 0, 1, 1, 1), 1),
        ] + usb_image_steps([13]) + [
            (("pins", 0, 1, 1, 0), 1),              # leave the bridge's bootloader: the updater program runs
            (("status", USB), None),                # until it reports finished
            (("pins", 0, 1, 1, 1), 1),
            (("pins", 0, 1, 1, 0), 1),
            (("status", USB), 1),
            # --- USB (2.40)
            (("usb-status",), 1), (("id", USB), 10),
            (("pins", 0, 1, 1, 1), 1),
        ] + usb_image_steps([13]) + [
            (("pins", 0, 1, 1, 0), 1),
            (("id", ECU), 3),                       # bridge is back, product check, Bootloader ECU identifies
        ] + image_steps(ECU, range(0, 5), checked=False)[1:] + [
            (("pins", 1, 0, 1, 0), 1),              # engine processor runs its updater, display stays held
            (("status", ECU), None),
            (("pins", 1, 1, 1, 0), 1),
            (("id", ECU), 1),                       # ftflash: did the bootloader change?
        ] + image_steps(DASH, range(0, 6), checked=False) + [
            (("pins", 1, 0, 0, 0), 2),              # FT Manager sends this one twice
            (("status", DASH), None),
            (("pins", 1, 1, 1, 0), 1),
            (("id", DASH), 2),                      # ftflash's look at the bootloader, then "Interface EN" identifies
        ] + image_steps(DASH, range(0, 6))[1:] + image_steps(ECU, range(0, 5)) + FINISH
        self.assertTrue(matches(story, expected), "\n" + diff(story, expected))

    def test_bridge_lines_are_each_written_then_compared(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.updater(clock, device).run()
        usb_lines = [t[0] for _, t in tap.requests if t in (("write", USB), ("compare", USB))]
        self.assertEqual(usb_lines, ["write", "compare"] * (len(usb_lines) // 2))
        self.assertEqual(len(usb_lines) // 2, 1024 // 64 + 2048 // 64)

    def test_second_reset_into_the_display_updater_follows_the_first_as_quickly_as_ft_manager_does(self):
        # FT Manager: reply, 2 s settle, reopen, 150 ms, send again. A later second reset could land
        # inside the bootloader rewrite on a real unit.
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.updater(clock, device).run()
        times = [t for t, token in tap.requests if token == ("pins", 1, 0, 0, 0)]
        self.assertGreaterEqual(len(times), 3)             # the pair, and the final restart
        self.assertLess(times[1] - times[0], 2.5)
        self.assertGreaterEqual(times[1] - times[0], 2.15)

    def test_new_firmware_is_asked_for_its_status_only_after_it_has_announced_itself(self):
        # FT Manager: wait for the firmware's broadcast, 300 ms more, then one status request
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        self.updater(clock, device).run()
        restart = max(i for i, (_, token) in enumerate(tap.requests) if token == ("pins", 1, 0, 0, 0))
        after = tap.requests[restart + 1:]
        self.assertEqual([token for _, token in after], [("status", ECU)])
        self.assertGreaterEqual(after[0][0], ecu.chip(ECU).started_at + ecu.boot_seconds + 0.3)

    def test_updater_that_reports_finished_gets_ft_managers_pause_before_the_next_reset(self):
        # FT Manager's poll loop sleeps its 50 ms once more after "finished"; the pin change adds its own 150 ms
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.updater(clock, device).run()
        requests = tap.requests
        back = next(i for i, (_, token) in enumerate(requests) if token == ("pins", 1, 1, 1, 0) and
                    requests[i - 1][1] == ("status", ECU) and i > 200)
        self.assertGreaterEqual(requests[back][0] - requests[back - 1][0], 0.2)

    def test_updater_programs_get_ten_seconds_before_their_status_is_asked(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        self.updater(clock, device).run()
        requests = tap.requests
        start = next(i for i, (_, token) in enumerate(requests) if token == ("pins", 1, 0, 1, 0))
        first_poll = next(t for t, token in requests[start:] if token == ("status", ECU))
        self.assertGreaterEqual(first_poll - requests[start][0], 10.0)

    def test_display_is_told_the_step_and_percentage_after_every_page_and_line(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        self.updater(clock, device).run()
        ecu_image = self.image("FT550_ECU")
        sent = [token for _, token in tap.requests if token[0] == "progress" and token[1] == ECU]
        erase = [t[3] for t in sent if t[2] == 1]
        write = [t[3] for t in sent if t[2] == 2]
        self.assertEqual(erase, [20, 40, 60, 80, 100, 100])                 # 5 pages, and FT Manager's closing call
        self.assertEqual(len(write), len(ecu_image.data) // 1024)
        self.assertEqual(write[-1], 100)
        self.assertEqual(write[0], round(1024 / len(ecu_image.data) * 100))

    def test_every_request_to_a_processor_in_its_bootloader_is_answered_first_time(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        self.updater(clock, device).run()
        writes = [token for _, token in tap.requests if token == ("write", ECU)]
        self.assertEqual(len(writes), len(self.image("FT550_ECU").data) // 1024)


class OutcomeTest(UpdaterCase):
    def test_old_unit_ends_up_with_new_firmware_bootloaders_and_bridge(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        report = self.updater(clock, device).run()
        self.assertEqual(ecu.bricked, [])
        self.assertEqual((ecu.chip(ECU).running.name, ecu.chip(DASH).running.name, ecu.chip(USB).running.name),
                         ("FT550_ECU", "Interface EN", "USB"))
        self.assertEqual((ecu.chip(ECU).boot_version, ecu.chip(DASH).boot_version, ecu.chip(USB).boot_version),
                         (198, 198, 235))
        self.assertEqual((report.before.version, report.after.version), (50000, 57200))
        self.assertEqual((report.after.version_ecu, report.after.version_ui), (57200, 57200))
        self.assertEqual(ecu.screen().mode, "dashboard")

    def test_report_says_what_happened_to_each_image(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        report = self.updater(clock, device).run()
        outcome = {name: what.split(":")[0] for name, what in report.images}
        self.assertEqual(outcome, {"USB BootUpdater": "skipped", "USB": "skipped", "Bootloader ECU": "skipped",
                                   "Bootloader Interface": "skipped", "Interface EN": "written",
                                   "FT550_ECU": "written"})

    def test_maps_are_untouched_by_a_normal_update(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        before = bytes(ecu.eeprom[4096:])
        report = self.updater(clock, device).run()
        self.assertEqual(bytes(ecu.eeprom[4096:]), before)
        self.assertFalse(ecu.maps_were_reset)
        self.assertFalse(report.factory_reset)

    def test_settings_memory_is_saved_to_a_file_before_anything_is_changed(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        original = bytes(ecu.eeprom)
        report = self.updater(clock, device).run()
        with open(report.backup_path, "rb") as fh:
            self.assertEqual(fh.read(), original)
        self.assertEqual(os.path.dirname(report.backup_path), self.tmp)
        first_change = next(i for i, (_, token) in enumerate(tap.requests) if token[0] == "pins")
        last_read = max(i for i, (_, token) in enumerate(tap.requests) if token == ("read",))
        self.assertLess(last_read, first_change)

    def test_display_gets_the_image_for_the_language_the_unit_is_set_to(self):
        for language, name in ((0, "Interface PT"), (1, "Interface EN"), (2, "Interface ES")):
            with self.subTest(language=language):
                clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, language=language))
                report = self.updater(clock, device).run()
                self.assertEqual(ecu.chip(DASH).running.name, name)
                self.assertEqual(report.after.language, language)

    def test_unit_without_a_valid_language_setting_gets_the_language_that_was_asked_for(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, language=7))
        self.updater(clock, device, language="ES").run()
        self.assertEqual(ecu.chip(DASH).running.name, "Interface ES")

    def test_firmware_that_is_slow_to_start_is_reported_as_written_but_not_yet_confirmed(self):
        # FT Manager does not treat this as a failure either: everything was verified while writing
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        ecu.boot_seconds = 300
        report = self.updater(clock, device).run()
        self.assertIsNone(report.after)
        self.assertTrue(any("not answered" in note for note in report.notes), report.notes)
        self.assertEqual(ecu.chip(ECU).running.name, "FT550_ECU")

    def test_unit_that_reports_another_version_afterwards_is_noted_rather_than_failed(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        ecu.reported_version = 57100
        report = self.updater(clock, device).run()
        self.assertEqual(report.after.version, 57100)
        self.assertTrue(any("5.71" in note and "5.72" in note for note in report.notes), report.notes)

    def test_normal_update_has_nothing_to_note(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        self.assertEqual(self.updater(clock, device).run().notes, [])

    def test_screen_shows_full_progress_of_the_last_image_before_the_restart(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        screens = []

        class Watcher(RecordingUi):
            def stage(inner, text):
                screen = ecu.screen()
                screens.append((text, screen.mode, screen.target, screen.step, screen.percent))

        self.updater(clock, device, ui=Watcher()).run()
        update_screens = [s for s in screens if s[1] == "update" and s[4] is not None]
        self.assertIn(("ECU", "write", 100), [s[2:] for s in update_screens])

    def test_progress_reaches_the_user_interface_for_each_image(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        ui = RecordingUi()
        self.updater(clock, device, ui=ui).run()
        ecu_image = self.image("FT550_ECU")
        self.assertIn((len(ecu_image.data), len(ecu_image.data), "FT550_ECU: writing"), ui.progress_calls)
        self.assertIn((5, 5, "FT550_ECU: erasing"), ui.progress_calls)


class RefusalTest(UpdaterCase):
    def test_firmware_for_another_product_is_refused_before_touching_anything(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, product_id=600))
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("FT600", str(caught.exception))
        self.assert_untouched(ecu, tap)

    def test_unit_already_on_this_version_is_left_alone(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, version=57200))
        with self.assertRaises(Refused):
            self.updater(clock, device).run()
        self.assert_untouched(ecu, tap)

    def test_reinstall_option_updates_a_unit_already_on_this_version(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, version=57200))
        report = self.updater(clock, device, reinstall=True).run()
        self.assertEqual(report.after.version, 57200)
        self.assertEqual(ecu.chip(ECU).running.name, "FT550_ECU")

    def test_downgrade_is_refused_because_ft_manager_would_wipe_the_maps(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, version=58000))
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("factory", str(caught.exception).lower())
        self.assert_untouched(ecu, tap)

    def test_beta_firmware_on_the_unit_is_refused_because_ft_manager_would_wipe_the_maps(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, compat=188))
        with self.assertRaises(Refused):
            self.updater(clock, device).run()
        self.assert_untouched(ecu, tap)

    def test_different_product_variant_is_refused_because_ft_manager_would_wipe_the_maps(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, product_var=100))
        with self.assertRaises(Refused):
            self.updater(clock, device).run()
        self.assert_untouched(ecu, tap)

    def test_factory_reset_cases_proceed_when_explicitly_allowed_and_then_wipe_the_maps(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, version=58000))
        report = self.updater(clock, device, allow_factory_reset=True).run()
        self.assertTrue(report.factory_reset)
        self.assertTrue(ecu.maps_were_reset)
        self.assertEqual(report.after.version, 57200)
        story = [token for token, _ in tap.story()]
        self.assertLess(story.index(("slot", ECU)), story.index(("pins", 1, 0, 0, 0)))
        self.assertGreater(story.index(("slot", ECU)), story.index(("version",)))

    def test_file_tied_to_one_units_serial_number_is_refused(self):
        # FT Manager does more for such files (before and after the restart) than ftflash implements
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        self.firmware.serial = ecu.serial_text
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("serial", str(caught.exception).lower())
        self.assertEqual(tap.requests, [])

    def test_file_whose_version_number_does_not_fit_the_units_version_field_is_refused(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        self.firmware.version = 70000
        with self.assertRaises(Refused):
            self.updater(clock, device).run()
        self.assertEqual(tap.requests, [])

    def test_unit_with_a_bootloader_older_than_1_60_is_refused(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, ecu_boot=150, dash_boot=150))
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("1.60", str(caught.exception))
        self.assert_untouched(ecu, tap)

    def test_unit_without_a_valid_language_setting_is_refused_until_a_language_is_given(self):
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, language=7))
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("language", str(caught.exception).lower())
        self.assert_untouched(ecu, tap)

    def test_asking_for_a_language_other_than_the_units_own_is_refused(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)           # unit is set to EN
        with self.assertRaises(Refused):
            self.updater(clock, device, language="ES").run()
        self.assert_untouched(ecu, tap)

    def test_low_usb_voltage_is_refused_unless_explicitly_accepted(self):
        # FT Manager warns below 4.5 V when the bridge firmware is newer than 2.00
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, usb_voltage_raw=500))    # about 4.0 V
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("4.0", str(caught.exception))
        self.assert_untouched(ecu, tap)
        clock, ecu, tap, device = self.rig(**dict(CURRENT_LOADERS, usb_voltage_raw=500))
        self.assertEqual(self.updater(clock, device, allow_low_usb_voltage=True).run().after.version, 57200)

    def test_unit_that_answers_nothing_is_refused_with_a_hint_about_the_ignition(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        ecu.chip(ECU).mode = ecu.chip(DASH).mode = "dead"           # bridge alive, processors silent
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("ignition", str(caught.exception).lower())
        self.assertFalse(any(token[0] == "pins" for _, token in tap.requests))

    def test_no_backup_directory_is_refused_unless_backup_is_explicitly_skipped(self):
        clock, ecu, tap, device = self.rig(**CURRENT_LOADERS)
        with self.assertRaises(Refused):
            Updater(device, self.firmware, clock=clock, options=Options(backup_dir=None)).run()
        self.assert_untouched(ecu, tap)

    def test_plan_reports_what_would_be_done_without_changing_anything(self):
        clock, ecu, tap, device = self.rig(**OLD_UNIT)
        plan = self.updater(clock, device).plan()
        self.assertEqual(plan.language, "EN")
        self.assertEqual([name for name, action in plan.images if action.startswith("update")],
                         ["USB BootUpdater", "USB", "Bootloader ECU", "Bootloader Interface", "Interface EN",
                          "FT550_ECU"])
        self.assertIsNone(plan.refusal)
        self.assert_untouched(ecu, tap)


class ActiveMapTest(UpdaterCase):
    """Current firmware has three map slots, older firmware four or five.

    FT Manager moves a map that is in use in slot 4 or 5 into one of the first three before it
    updates. ftflash cannot rewrite maps, so it refuses and says what to do on the unit.
    """
    FOUR_SLOTS = dict(CURRENT_LOADERS, compat=170)      # Device.Adjust_Max_Count: 158..170 -> 4 slots
    FIVE_SLOTS = dict(CURRENT_LOADERS, compat=157)      # below 158 -> 5 slots
    THREE_SLOTS = dict(CURRENT_LOADERS, compat=190)     # above 170 -> 3 slots

    def test_map_in_use_in_slot_four_is_refused_before_touching_anything(self):
        clock, ecu, tap, device = self.rig(**dict(self.FOUR_SLOTS, active_map=3))
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("slot 4", str(caught.exception))
        self.assert_untouched(ecu, tap)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_map_in_use_in_slot_five_is_refused(self):
        clock, ecu, tap, device = self.rig(**dict(self.FIVE_SLOTS, active_map=4))
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("slot 5", str(caught.exception))
        self.assert_untouched(ecu, tap)

    def test_map_in_use_in_one_of_the_first_three_slots_is_updated(self):
        for slot in (0, 1, 2):
            with self.subTest(slot=slot):
                clock, ecu, tap, device = self.rig(**dict(self.FIVE_SLOTS, active_map=slot))
                self.assertEqual(self.updater(clock, device).run().after.version, 57200)

    def test_learning_the_active_slot_sends_nothing_to_the_unit(self):
        clock, ecu, tap, device = self.rig(**dict(self.FOUR_SLOTS, active_map=1))
        plan = self.updater(clock, device).plan()
        self.assertEqual(plan.active_map, 1)
        self.assertEqual(tap.story(), [(("status", ECU), 1), (("usb-status",), 1)])

    def test_unit_with_more_than_three_slots_that_does_not_say_which_is_in_use_is_refused(self):
        clock, ecu, tap, device = self.rig(**dict(self.FOUR_SLOTS, realtime_layout=None))
        with self.assertRaises(Refused) as caught:
            self.updater(clock, device).run()
        self.assertIn("slot 1, 2 or 3", str(caught.exception))
        self.assert_untouched(ecu, tap)

    def test_owner_can_vouch_for_the_active_slot_when_the_unit_does_not_say(self):
        clock, ecu, tap, device = self.rig(**dict(self.FOUR_SLOTS, realtime_layout=None))
        report = self.updater(clock, device, active_map_checked=True).run()
        self.assertEqual(report.after.version, 57200)

    def test_owners_word_does_not_outweigh_a_unit_that_says_slot_four(self):
        clock, ecu, tap, device = self.rig(**dict(self.FOUR_SLOTS, active_map=3))
        with self.assertRaises(Refused):
            self.updater(clock, device, active_map_checked=True).run()
        self.assert_untouched(ecu, tap)

    def test_unit_that_has_only_three_slots_is_updated_without_knowing_the_active_one(self):
        clock, ecu, tap, device = self.rig(**dict(self.THREE_SLOTS, realtime_layout=None))
        self.assertEqual(self.updater(clock, device).run().after.version, 57200)

    def test_single_map_variant_is_updated_without_knowing_the_active_one(self):
        # Device.Adjust_Max_Count: product variant 800 has one slot
        clock, ecu, tap, device = self.rig(**dict(self.FIVE_SLOTS, product_var=800, realtime_layout=None))
        self.firmware.product_var = 800
        self.assertEqual(self.updater(clock, device).run().after.version, 57200)

    def test_real_time_packet_in_a_layout_newer_than_known_counts_as_not_saying(self):
        clock, ecu, tap, device = self.rig(**dict(self.FOUR_SLOTS, realtime_layout=15, active_map=0))
        with self.assertRaises(Refused):
            self.updater(clock, device).run()
        self.assert_untouched(ecu, tap)

    def test_slot_number_no_unit_can_have_counts_as_not_saying(self):
        clock, ecu, tap, device = self.rig(**dict(self.FIVE_SLOTS, active_map=9))
        plan = self.updater(clock, device).plan()
        self.assertIsNone(plan.active_map)
        self.assertIsNotNone(plan.refusal)

    def test_broadcast_left_switched_off_is_switched_back_on_to_learn_the_active_slot(self):
        # e.g. an earlier run was stopped in the middle of its settings backup
        clock, ecu, tap, device = self.rig(**dict(self.FOUR_SLOTS, active_map=2))
        ecu.broadcast_enabled = False
        plan = self.updater(clock, device).plan()
        self.assertEqual(plan.active_map, 2)
        self.assertIsNone(plan.refusal)
        self.assertEqual(tap.story(), [(("status", ECU), 1), (("usb-status",), 1), (("broadcast",), 1)])

    def test_factory_reset_wipes_the_maps_anyway_so_the_active_slot_does_not_matter(self):
        clock, ecu, tap, device = self.rig(**dict(self.FIVE_SLOTS, version=58000, active_map=4))
        report = self.updater(clock, device, allow_factory_reset=True).run()
        self.assertTrue(ecu.maps_were_reset)
        self.assertEqual(report.after.version, 57200)

    def test_plan_warns_that_maps_beyond_the_third_slot_will_not_be_selectable_afterwards(self):
        clock, ecu, tap, device = self.rig(**dict(self.FIVE_SLOTS, active_map=0))
        plan = self.updater(clock, device).plan()
        self.assertEqual((plan.map_slots, plan.active_map), (5, 0))
        self.assertTrue(any("slots 4 and 5" in note for note in plan.notes), plan.notes)

    def test_plan_for_a_three_slot_unit_has_nothing_to_say_about_slots(self):
        clock, ecu, tap, device = self.rig(**dict(self.THREE_SLOTS, active_map=2))
        plan = self.updater(clock, device).plan()
        self.assertEqual((plan.map_slots, plan.active_map), (3, 2))
        self.assertEqual(plan.notes, [])


if __name__ == "__main__":
    unittest.main()
