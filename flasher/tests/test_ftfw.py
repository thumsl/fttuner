"""Reading .ftfw firmware files.

Expected values come from FuelTech's own loader (BootloaderFTFW.LoadFromBinaryFile) run by
tools/oracle on the same files: every metadata field, plus SHA-256 of each large array.
"""
import hashlib
import os
import unittest

from ftflash import ftfw
from tests.support import golden

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
REAL_DIR = os.path.join(os.path.dirname(os.path.dirname(HERE)), "installer-payload", "FTFW")


def sha(data):
    return None if data is None else hashlib.sha256(bytes(data)).hexdigest()


def length(data):
    return -1 if data is None else len(data)


def summary(fw):
    """ftflash's reading of a file, in the shape of FuelTech's summary."""
    files = []
    for m in fw.files:
        d = {"Name": m.name, "FileName": m.file_name, "DevType": m.dev, "CiType": m.ci, "StartDelay": m.start_delay,
             "EndDelay": m.end_delay, "Language": m.language, "BootUpdater": m.boot_updater, "Version": m.version,
             "XTEA_OldPass": m.xtea_old, "Crc16": m.crc16, "Crc32": m.crc32, "Crc32_Inv": m.crc32_inv,
             "AddressCount": len(m.addresses), "AddressMin": m.start, "AddressMax": m.end,
             "AddressFirst": m.addresses[0], "AddressContiguous": m.contiguous,
             "AddressSha256": sha(m.addresses.tobytes()),
             "ValueLength": length(m.data), "ValueSha256": sha(m.data),
             "Crc16ValueLength": length(m.crc16_block), "Crc16ValueSha256": sha(m.crc16_block),
             "Crc32ValueLength": length(m.crc32_block), "Crc32ValueSha256": sha(m.crc32_block),
             "Crc32InvValueLength": length(m.crc32_inv_block), "Crc32InvValueSha256": sha(m.crc32_inv_block)}
        files.append(d)
    return {"FtfwVersion": fw.ftfw_version, "Nome": fw.name, "Serial": fw.serial, "Version": fw.version,
            "FwCAN": fw.fw_can, "ProductID": fw.product_id, "ProductVar": fw.product_var, "ModelID": fw.model_id,
            "Files": files}


def normalised(theirs):
    """FuelTech's summary with unset fields in the shape ftflash reports them."""
    out = dict(theirs)
    out["Files"] = [dict(f, XTEA_OldPass=bool(f["XTEA_OldPass"]), Crc16=f["Crc16"] or 0, Crc32=f["Crc32"] or 0,
                         Crc32_Inv=f["Crc32_Inv"] or 0) for f in theirs["Files"]]
    out["Serial"] = theirs["Serial"] or ""
    return out


class ContainerCipherTest(unittest.TestCase):
    def test_decrypts_what_fueltechs_cipher_encrypted(self):
        for call, result in golden.cases("ftfw_crypto"):
            with self.subTest(length=len(call["data"]) // 2):
                self.assertEqual(ftfw.decrypt_container(bytes.fromhex(result["result"])).hex(), call["data"])

    def test_data_that_is_not_a_whole_number_of_cipher_blocks_is_rejected(self):
        with self.assertRaises(ftfw.FtfwError):
            ftfw.decrypt_container(bytes(17))

    def test_data_encrypted_with_another_key_is_rejected(self):
        with self.assertRaises(ftfw.FtfwError):
            ftfw.decrypt_container(bytes(range(64)))


class FixtureTest(unittest.TestCase):
    maxDiff = None

    def test_encrypted_file_reads_the_same_as_fueltechs_loader_reads_it(self):
        want = golden.load("ftfw_fixture_ft550")["results"][1]["result"]
        got = ftfw.load(os.path.join(FIXTURES, "ft550_synthetic.ftfw"))
        self.assertEqual(summary(got), normalised(want))

    def test_unencrypted_file_is_accepted_like_fueltechs_loader_accepts_it(self):
        want = golden.load("ftfw_fixture_ft550")["results"][3]["result"]
        got = ftfw.load(os.path.join(FIXTURES, "ft550_synthetic_plain.ftfw"))
        self.assertEqual(summary(got), normalised(want))

    def test_image_contents_are_the_bytes_that_were_put_in(self):
        # the fixture's images are filled with (i*131 + seed*17 + (i>>8)*7) & 0xFF, ECU image seed 8
        fw = ftfw.load(os.path.join(FIXTURES, "ft550_synthetic.ftfw"))
        ecu = fw.files[7]
        self.assertEqual(ecu.name, "FT550_ECU")
        self.assertEqual(ecu.data[:4], bytes([(i * 131 + 8 * 17) & 0xFF for i in range(4)]))
        self.assertEqual(ecu.data[300], (300 * 131 + 8 * 17 + 7) & 0xFF)
        self.assertEqual((ecu.start, ecu.end, len(ecu.data)), (0x10000, 0x10000 + 6144 - 1, 6144))


class BadFileTest(unittest.TestCase):
    def write(self, data):
        import tempfile
        fh = tempfile.NamedTemporaryFile(suffix=".ftfw", delete=False)
        fh.write(data)
        fh.close()
        self.addCleanup(os.unlink, fh.name)
        return fh.name

    def test_random_bytes_are_not_a_firmware_file(self):
        with self.assertRaises(ftfw.FtfwError):
            ftfw.load(self.write(bytes(range(256)) * 4))

    def test_empty_file_is_not_a_firmware_file(self):
        with self.assertRaises(ftfw.FtfwError):
            ftfw.load(self.write(b""))

    def test_truncated_file_is_reported_not_half_read(self):
        with open(os.path.join(FIXTURES, "ft550_synthetic_plain.ftfw"), "rb") as fh:
            whole = fh.read()
        with self.assertRaises(ftfw.FtfwError):
            ftfw.load(self.write(whole[:len(whole) // 2]))

    def test_serialized_object_of_another_class_is_refused(self):
        with open(os.path.join(FIXTURES, "ft550_synthetic_plain.ftfw"), "rb") as fh:
            whole = fh.read()
        other = whole.replace(b"FTBootloader.BootloaderFTFW", b"FTBootloader.BootloaderXXXX", 1)
        self.assertNotEqual(other, whole)
        with self.assertRaises(ftfw.FtfwError):
            ftfw.load(self.write(other))


@unittest.skipUnless(os.path.isdir(REAL_DIR), "FuelTech firmware folder not present")
class RealFirmwareTest(unittest.TestCase):
    maxDiff = None


def _add_real(name):
    def test(self):
        g = golden.load(name)
        path = os.path.join(REAL_DIR, g["calls"][0]["file"])
        if not os.path.exists(path):
            self.skipTest("missing " + path)
        self.assertEqual(summary(ftfw.load(path)), normalised(g["results"][0]["result"]))
    test.__name__ = "test_reads_" + name[len("ftfw_real_"):] + "_like_fueltechs_loader"
    setattr(RealFirmwareTest, test.__name__, test)


for _name in golden.names("ftfw_real_"):
    _add_real(_name)


if __name__ == "__main__":
    unittest.main()
