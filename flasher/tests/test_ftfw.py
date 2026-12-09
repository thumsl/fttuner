"""Reading .ftfw firmware files.

The files read here are written by the tests' own code (tests/support/firmware.py) from a plain
description, so what is read is compared with what was put in.
"""
import os
import tempfile
import unittest
from array import array

from ftflash import ftfw
from tests.support import firmware

# NIST SP 800-38A, F.2.5 and F.2.6: CBC-AES256
SP800_38A_KEY = bytes.fromhex("603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4")
SP800_38A_IV = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
SP800_38A_PLAIN = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a" "ae2d8a571e03ac9c9eb76fac45af8e51"
                                "30c81c46a35ce411e5fbc1191a0a52ef" "f69f2445df4f9b17ad2b417be66c3710")
SP800_38A_CIPHER = bytes.fromhex("f58c4c04d6e5f1ba779eabfb5f7bfbd6" "9cfc4e967edb808d679f777bc6702c7d"
                                 "39f23369a9d9bacfa530e26304231461" "b2eb05e2c39be9fcda6c19078c6a9d1b")


class ContainerCipherTest(unittest.TestCase):
    def test_decryption_is_standard_aes_256_cbc(self):
        self.assertEqual(ftfw._aes_cbc_decrypt(SP800_38A_KEY, SP800_38A_IV, SP800_38A_CIPHER), SP800_38A_PLAIN)

    def test_the_tests_encrypt_with_standard_aes_256_cbc(self):
        # FIPS-197, C.3
        self.assertEqual(firmware.aes256_cbc_encrypt(bytes(range(32)), bytes(16),
                                                     bytes.fromhex("00112233445566778899aabbccddeeff")).hex(),
                         "8ea2b7ca516745bfeafc49904b496089")
        self.assertEqual(firmware.aes256_cbc_encrypt(SP800_38A_KEY, SP800_38A_IV, SP800_38A_PLAIN), SP800_38A_CIPHER)

    def test_decrypts_what_was_encrypted_with_ft_managers_key_and_padding(self):
        for n in (0, 1, 15, 16, 17, 100):
            data = firmware.filler(n, 31)
            with self.subTest(length=n):
                sealed = firmware.encrypt_container(data)
                self.assertEqual(len(sealed), (n // 16 + 1) * 16)
                self.assertEqual(ftfw.decrypt_container(sealed), data)

    def test_data_that_is_not_a_whole_number_of_cipher_blocks_is_rejected(self):
        with self.assertRaises(ftfw.FtfwError):
            ftfw.decrypt_container(bytes(17))

    def test_data_encrypted_with_another_key_is_rejected(self):
        with self.assertRaises(ftfw.FtfwError):
            ftfw.decrypt_container(bytes(range(64)))


class FixtureTest(unittest.TestCase):
    FIRMWARE = ("ftfw_version", "nome", "serial", "version", "fw_can", "product_id", "product_var", "model_id")
    IMAGE = ("name", "file_name", "dev", "ci", "version", "boot_updater", "language", "start_delay", "end_delay",
             "xtea_old", "crc16", "crc32", "crc32_inv")

    def assert_reads_as_described(self, got, fw):
        self.assertEqual([getattr(got, "name" if key == "nome" else key) for key in self.FIRMWARE],
                         [fw[key] for key in self.FIRMWARE])
        self.assertEqual(len(got.files), len(fw["files"]))
        for m, want in zip(got.files, fw["files"]):
            with self.subTest(image=want["name"]):
                self.assertEqual([getattr(m, key) for key in self.IMAGE], [want[key] for key in self.IMAGE])
                end = want["start"] + want["length"] - 1
                self.assertEqual((m.start, m.end, m.contiguous), (want["start"], end, True))
                self.assertEqual(m.addresses, array("I", range(want["start"], end + 1)))
                self.assertEqual(m.data, firmware.filler(want["length"], want["seed"]))
                self.assertIsNone(m.crc16_block)
                self.assertEqual(m.crc32_block, firmware.filler(want["crc_block"], want["seed"] + 100))
                self.assertEqual(m.crc32_inv_block, firmware.filler(want["crc_block"], want["seed"] + 200))

    def test_encrypted_file_reads_as_what_was_put_in(self):
        self.assert_reads_as_described(ftfw.load(firmware.path("ft550.ftfw")), firmware.FT550)

    def test_unencrypted_file_is_accepted_and_reads_as_what_was_put_in(self):
        self.assert_reads_as_described(ftfw.load(firmware.path("ft550_plain.ftfw")), firmware.FT550)

    def test_file_for_a_can_module_reads_as_one(self):
        self.assert_reads_as_described(ftfw.load(firmware.path("can_module.ftfw")), firmware.CAN_MODULE)

    def test_image_contents_are_the_bytes_that_were_put_in(self):
        # the images are filled with (i*131 + seed*17 + (i>>8)*7) & 0xFF, ECU image seed 8
        fw = ftfw.load(firmware.path("ft550.ftfw"))
        ecu = fw.files[7]
        self.assertEqual(ecu.name, "FT550_ECU")
        self.assertEqual(ecu.data[:4], bytes([(i * 131 + 8 * 17) & 0xFF for i in range(4)]))
        self.assertEqual(ecu.data[300], (300 * 131 + 8 * 17 + 7) & 0xFF)
        self.assertEqual((ecu.start, ecu.end, len(ecu.data)), (0x10000, 0x10000 + 6144 - 1, 6144))


class BadFileTest(unittest.TestCase):
    def write(self, data):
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
        whole = firmware.stream(firmware.FT550)
        with self.assertRaises(ftfw.FtfwError):
            ftfw.load(self.write(whole[:len(whole) // 2]))

    def test_serialized_object_of_another_class_is_refused(self):
        whole = firmware.stream(firmware.FT550)
        other = whole.replace(b"FTBootloader.BootloaderFTFW", b"FTBootloader.BootloaderXXXX", 1)
        self.assertNotEqual(other, whole)
        with self.assertRaises(ftfw.FtfwError):
            ftfw.load(self.write(other))


if __name__ == "__main__":
    unittest.main()
