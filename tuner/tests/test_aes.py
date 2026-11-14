"""The AES decryption used to unwrap FT Manager's newer tune files."""
import unittest

from fttune import aes


class AesTest(unittest.TestCase):
    def test_the_standards_own_example_with_a_256_bit_key(self):           # FIPS 197, appendix C.3
        key = bytes(range(32))
        keys = aes._round_keys(key)
        plain = aes._decrypt_block(bytes.fromhex("8ea2b7ca516745bfeafc49904b496089"), keys)
        self.assertEqual(plain.hex(), "00112233445566778899aabbccddeeff")

    def test_the_standards_own_example_with_a_128_bit_key(self):           # FIPS 197, appendix C.1
        plain = aes._decrypt_block(bytes.fromhex("69c4e0d86a7b0430d8cdb78070b4c55a"), aes._round_keys(bytes(range(16))))
        self.assertEqual(plain.hex(), "00112233445566778899aabbccddeeff")

    def test_data_that_is_not_whole_blocks_is_refused(self):
        with self.assertRaises(ValueError):
            aes.decrypt_cbc(b"x" * 17, bytes(32), bytes(16))

    def test_data_whose_padding_is_wrong_is_refused(self):
        with self.assertRaises(ValueError):
            aes.decrypt_cbc(bytes(32), bytes(range(32)), bytes(16))


if __name__ == "__main__":
    unittest.main()
