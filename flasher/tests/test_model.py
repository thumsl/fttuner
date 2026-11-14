import unittest

from ftflash import model
from tests.support import golden


class BootInfoTest(unittest.TestCase):
    FIELDS = [("ci", "CI"), ("boot_version", "VersionBoot"), ("page_count", "PageCount"), ("line_count", "LineCount"),
              ("line_size", "LineSize"), ("password", "Password"), ("language", "Idioma"),
              ("version_main", "VersionMain"), ("version_hardware", "VersionHardware"), ("product_id", "ProductID"),
              ("product_var", "ProductVar"), ("serial", "Serial"), ("version_ci", "VersionCI"),
              ("ft_class", "FTClass")]

    def test_every_field_matches_fueltech_for_recorded_replies(self):
        seen = 0
        for call, result in golden.cases("pure_boot_info"):
            if "exception" in result:
                continue
            info = model.BootInfo.parse(bytes.fromhex(call["data"]))
            for mine, theirs in self.FIELDS:
                with self.subTest(length=len(call["data"]) // 2, field=theirs):
                    self.assertEqual(getattr(info, mine), result["result"][theirs])
            seen += 1
        self.assertEqual(seen, 18)

    def test_reply_too_short_to_hold_the_basic_fields_is_rejected(self):
        short = [c for c, r in golden.cases("pure_boot_info") if "exception" in r]
        self.assertEqual(len(short), 1)
        with self.assertRaises(ValueError):
            model.BootInfo.parse(bytes.fromhex(short[0]["data"]))


class StatusInfoTest(unittest.TestCase):
    FIELDS = [("compat", "Versao_COMPAT"), ("version", "Versao_GERAL"), ("version_ecu", "Versao_ECU"),
              ("version_ui", "Versao_UI"), ("boot_ecu", "Boot_ECU"), ("boot_ui", "Boot_UI"),
              ("product_id", "ProductID"), ("language", "Language"), ("hardware_ecu", "Hard_Ver_ECU"),
              ("hardware_ui", "Hard_Ver_UI"), ("serial", "SERIAL"), ("product_var", "ProductVar"),
              ("memory_var", "MemoryVar"), ("crc_ecu", "Crc32ECU"), ("crc_ui", "Crc32UI"),
              ("updater_state", "BootUpdaterState"), ("fw_first", "FW_VERSION_FIRST"),
              ("fw_conv", "FW_VERSION_CONV"), ("fw_beta", "FW_VERSION_BETA"), ("fw_factdef", "FW_VERSION_FACTDEF"),
              ("ft_class", "FT_CLASS")]

    @staticmethod
    def payload(call):
        raw = bytes.fromhex(call["data"])
        return raw[7:-2]

    def test_every_field_matches_fueltech_for_full_and_truncated_replies(self):
        seen = 0
        for call, result in golden.cases("pure_status_info"):
            if result["result"] is None:
                continue
            info = model.StatusInfo.parse(self.payload(call))
            for mine, theirs in self.FIELDS:
                with self.subTest(length=len(self.payload(call)), field=theirs):
                    self.assertEqual(getattr(info, mine), result["result"][theirs])
            seen += 1
        self.assertEqual(seen, 10)

    def test_reply_shorter_than_the_serial_number_yields_nothing(self):
        for call, result in golden.cases("pure_status_info"):
            if result["result"] is None:
                with self.subTest(length=len(self.payload(call))):
                    self.assertIsNone(model.StatusInfo.parse(self.payload(call)))

    def test_datalogger_size_follows_the_memory_variant(self):
        # StatusInfo.GetDataloggerMemorySize(incHeader: true): 65534 or 32768 pages of 256 bytes
        big = model.StatusInfo.parse(self.payload(golden.cases("pure_status_info")[0][0]))
        self.assertEqual(big.memory_var, 1)
        self.assertEqual(big.datalogger_size(), 65534 * 256)
        small = model.StatusInfo.parse(self.payload(golden.cases("pure_status_info")[1][0]))
        self.assertEqual(small.memory_var, 0)
        self.assertEqual(small.datalogger_size(), 32768 * 256)


class UsbStatusTest(unittest.TestCase):
    def test_every_field_matches_fueltech_for_full_and_truncated_replies(self):
        for call, result in golden.cases("pure_usb_status"):
            status = model.UsbStatus.parse(bytes.fromhex(call["data"]))
            want = result["result"]
            with self.subTest(data=call["data"]):
                self.assertEqual(status.version, want["Versao"])
                self.assertAlmostEqual(status.voltage, want["Tensao"], places=9)
                self.assertEqual(status.processor, want["UsbProcessorId"])
                self.assertEqual(status.boot_version, want["VersaoBoot"])


class ActiveMapSlotTest(unittest.TestCase):
    """The firmware's real-time packet says which map slot is in use; FT Manager reads it from there."""
    KNOWN_LAYOUTS = range(0, 15)            # RealTimeValues.UpdateRealTime knows versions 0..14

    @staticmethod
    def payload(call):
        return bytes.fromhex(call["data"])[7:-2]

    def test_slot_is_read_where_fueltech_reads_it_in_every_layout_version_it_knows(self):
        seen = set()
        for call, result in golden.cases("pure_realtime"):
            theirs = result["result"]
            if "threw" in theirs or theirs["RealTimeVer"] not in self.KNOWN_LAYOUTS:
                continue
            with self.subTest(layout=theirs["RealTimeVer"]):
                self.assertEqual(model.active_map_slot(self.payload(call)), theirs["ActiveAdjust"])
            seen.add(theirs["RealTimeVer"])
        self.assertEqual(seen, set(self.KNOWN_LAYOUTS))

    def test_layout_versions_newer_than_ft_manager_knows_are_not_guessed_at(self):
        # FT Manager itself falls back to the oldest layout for these, which would read some other field
        newer = [call for call, result in golden.cases("pure_realtime")
                 if result["result"]["RealTimeVer"] not in self.KNOWN_LAYOUTS]
        self.assertEqual(len(newer), 3)
        for call in newer:
            self.assertIsNone(model.active_map_slot(self.payload(call)))

    def test_packet_cut_off_before_the_slot_field_yields_nothing(self):
        # in the recordings every field holds a non-zero pattern, so 0 means FuelTech never got to read it
        cut_short = [(call, result["result"]) for call, result in golden.cases("pure_realtime")
                     if "threw" in result["result"]]
        self.assertEqual(len(cut_short), 5)
        for call, theirs in cut_short:
            with self.subTest(layout=theirs["RealTimeVer"], length=len(self.payload(call))):
                expected = theirs["ActiveAdjust"] or None
                self.assertEqual(model.active_map_slot(self.payload(call)), expected)

    def test_empty_packet_yields_nothing(self):
        self.assertIsNone(model.active_map_slot(b""))
        self.assertIsNone(model.active_map_slot(b"\x00"))


class VersionTextTest(unittest.TestCase):
    def test_firmware_version_number_reads_as_major_minor(self):
        self.assertEqual(model.version_text(57200), "5.72")
        self.assertEqual(model.version_text(55000), "5.50")

    def test_sub_release_digits_are_shown_when_present(self):
        self.assertEqual(model.version_text(57201), "5.72.01")

    def test_small_numbers_are_shown_as_bootloader_style_versions(self):
        self.assertEqual(model.version_text(198), "1.98")
        self.assertEqual(model.version_text(240), "2.40")


if __name__ == "__main__":
    unittest.main()
