"""FuelTech firmware files (.ftfw).

A .ftfw is a .NET BinaryFormatter dump of FT Manager's BootloaderFTFW object, usually
wrapped in AES-256-CBC with a key derived from a password that is built into FT Manager.
Inside is a list of images, one per chip (and per display language), each with its target
addresses and checksums. The image bytes themselves are scrambled for the chip's own
bootloader and are passed on untouched.
"""
import ctypes
import ctypes.util
import hashlib
from array import array

from . import nrbf

# BootloaderFTFW.CRYPT_PASS and the salt used by FTManager_Bll.Util.EncDec
_PASSWORD = bytes([35, 68, 50, 65, 76, 65, 78, 111, 80, 33, 104, 112, 110, 118, 68, 37, 79, 111, 74, 78,
                   74, 108, 66, 38, 77, 57, 65, 89, 48, 104])
_SALT = b"Ivan Medvedev"

CLASS_NAME = "FTManager_Bll.FTBootloader.BootloaderFTFW"
BLOCK = 16


class FtfwError(Exception):
    """The file is not a firmware file this tool can use."""


def _derive_key_iv():
    """What .NET's PasswordDeriveBytes(password, salt) yields for GetBytes(32) then GetBytes(16).

    SHA-1, 100 rounds; output beyond the first 20 bytes comes from hashing a decimal counter
    in front of the 99-round value. The second call re-reads 8 leftover bytes from a wrong
    offset (a long-standing .NET quirk), so the IV starts with key bytes 8..15.
    """
    base = hashlib.sha1(_PASSWORD + _SALT).digest()
    for _ in range(98):
        base = hashlib.sha1(base).digest()
    stream = hashlib.sha1(base).digest() + hashlib.sha1(b"1" + base).digest()
    return stream[:32], stream[8:16] + hashlib.sha1(b"2" + base).digest()[:8]


def _aes_cbc_decrypt(key, iv, data):
    """AES-256-CBC without padding removal, through macOS CommonCrypto or else OpenSSL's libcrypto."""
    try:
        crypt = ctypes.CDLL("/usr/lib/libSystem.B.dylib").CCCrypt
    except (OSError, AttributeError):
        return _openssl_cbc_decrypt(key, iv, data)
    crypt.restype = ctypes.c_int32
    crypt.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_size_t,
                      ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t,
                      ctypes.POINTER(ctypes.c_size_t)]
    out = ctypes.create_string_buffer(len(data))
    moved = ctypes.c_size_t(0)
    # kCCDecrypt = 1, kCCAlgorithmAES = 0, no padding option: the padding is checked below
    status = crypt(1, 0, 0, key, len(key), iv, data, len(data), out, len(data), ctypes.byref(moved))
    if status != 0 or moved.value != len(data):
        raise FtfwError("AES decryption failed (status %d)" % status)
    return out.raw


def _openssl_cbc_decrypt(key, iv, data):
    name = ctypes.util.find_library("crypto")
    try:
        lib = ctypes.CDLL(name) if name else None
    except OSError:
        lib = None
    if lib is None or not hasattr(lib, "EVP_aes_256_cbc"):
        raise FtfwError("AES support is not available on this system (needs macOS CommonCrypto or OpenSSL's libcrypto)")
    p = ctypes.c_void_p
    lib.EVP_CIPHER_CTX_new.restype, lib.EVP_CIPHER_CTX_new.argtypes = p, []
    lib.EVP_CIPHER_CTX_free.restype, lib.EVP_CIPHER_CTX_free.argtypes = None, [p]
    lib.EVP_aes_256_cbc.restype, lib.EVP_aes_256_cbc.argtypes = p, []
    lib.EVP_DecryptInit_ex.restype = ctypes.c_int
    lib.EVP_DecryptInit_ex.argtypes = [p, p, p, ctypes.c_char_p, ctypes.c_char_p]
    lib.EVP_CIPHER_CTX_set_padding.restype, lib.EVP_CIPHER_CTX_set_padding.argtypes = ctypes.c_int, [p, ctypes.c_int]
    lib.EVP_DecryptUpdate.restype = ctypes.c_int
    lib.EVP_DecryptUpdate.argtypes = [p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int), ctypes.c_char_p, ctypes.c_int]
    ctx = lib.EVP_CIPHER_CTX_new()
    if not ctx:
        raise FtfwError("AES decryption failed (no OpenSSL context)")
    try:
        out = ctypes.create_string_buffer(len(data) + BLOCK)
        moved = ctypes.c_int(0)
        # The padding is checked by the caller, as with CommonCrypto above
        if (lib.EVP_DecryptInit_ex(ctx, lib.EVP_aes_256_cbc(), None, key, iv) != 1
                or lib.EVP_CIPHER_CTX_set_padding(ctx, 0) != 1
                or lib.EVP_DecryptUpdate(ctx, out, ctypes.byref(moved), data, len(data)) != 1
                or moved.value != len(data)):
            raise FtfwError("AES decryption failed (OpenSSL)")
        return out.raw[:len(data)]
    finally:
        lib.EVP_CIPHER_CTX_free(ctx)


def decrypt_container(data):
    """Undo FT Manager's EncDec.Encrypt. Raises FtfwError if the data was not made by it."""
    if not data or len(data) % BLOCK:
        raise FtfwError("not an encrypted firmware container (length %d)" % len(data))
    key, iv = _derive_key_iv()
    plain = _aes_cbc_decrypt(key, iv, bytes(data))
    pad = plain[-1]
    if not 1 <= pad <= BLOCK or plain[-pad:] != bytes([pad]) * pad:
        raise FtfwError("not an encrypted firmware container (wrong key or damaged file)")
    return plain[:-pad]


class MemoryFile:
    """One image: where it goes, what to write, and how the chip can check it."""

    def __init__(self, obj):
        def enum(value):
            return value["value__"] if isinstance(value, nrbf.Instance) else int(value or 0)

        self.name = obj.field("Name") or ""
        self.file_name = obj.field("FileName") or ""
        self.dev = enum(obj.field("DevType"))
        self.ci = enum(obj.field("CiType"))
        self.version = obj.field("Version") or 0
        self.boot_updater = bool(obj.field("BootUpdater"))
        self.language = obj.field("Language") or ""
        self.start_delay = obj.field("StartDelay") or 0
        self.end_delay = obj.field("EndDelay") or 0
        self.xtea_old = bool(obj.field("XTEA_OldPass"))
        self.crc16 = obj.field("Crc16") or 0
        self.crc32 = obj.field("Crc32") or 0
        self.crc32_inv = obj.field("Crc32_Inv") or 0
        self.crc16_block = obj.field("Crc16_MemoryValue")
        self.crc32_block = obj.field("Crc32_MemoryValue")
        self.crc32_inv_block = obj.field("Crc32_Inv_MemoryValue")
        self.data = obj.field("MemoryValue")
        self.addresses = obj.field("MemoryAddress")
        if not isinstance(self.data, bytes) or not isinstance(self.addresses, array) or self.addresses.typecode != "I":
            raise FtfwError("image %r has no usable address/data arrays" % self.name)
        if not self.data or len(self.addresses) != len(self.data):
            raise FtfwError("image %r: %d addresses for %d data bytes" % (self.name, len(self.addresses), len(self.data)))
        for block in (self.crc16_block, self.crc32_block, self.crc32_inv_block):
            if block is not None and not isinstance(block, bytes):
                raise FtfwError("image %r has a malformed checksum block" % self.name)
        self.start = min(self.addresses)
        self.end = max(self.addresses)
        first = self.addresses[0]
        self.contiguous = (first == self.start and self.end - self.start + 1 == len(self.addresses) and
                           self.addresses == array("I", range(first, first + len(self.addresses))))

    def __repr__(self):
        return "MemoryFile(%r, dev=%d, ci=%d, 0x%X..0x%X)" % (self.name, self.dev, self.ci, self.start, self.end)


class Firmware:
    def __init__(self, root, path=None):
        if not isinstance(root, nrbf.Instance) or root.class_name != CLASS_NAME:
            raise FtfwError("file holds a %s, not FuelTech firmware" % getattr(root, "class_name", type(root).__name__))
        self.path = path
        self.ftfw_version = root.field("FtfwVersion") or 0
        self.name = root.field("Nome") or ""
        self.serial = root.field("Serial") or ""
        self.version = root.field("Version") or 0
        self.fw_can = bool(root.field("FwCAN"))
        self.product_id = root.field("ProductID") or 0
        self.product_var = root.field("ProductVar") or 0
        self.model_id = root.field("ModelID") or 0
        listing = root.field("MemoryMapList")
        if not isinstance(listing, nrbf.Instance) or not isinstance(listing.get("_items"), list):
            raise FtfwError("firmware file has no image list")
        items = listing["_items"][:listing.get("_size", 0)]
        if not items or not all(isinstance(item, nrbf.Instance) for item in items):
            raise FtfwError("firmware file has an empty or damaged image list")
        self.files = [MemoryFile(item) for item in items]


def parse(raw, path=None):
    """Decode file contents: encrypted container first, then plain, like FT Manager does."""
    if not raw:
        raise FtfwError("empty file")
    attempts = []
    try:
        attempts.append(decrypt_container(raw))
    except FtfwError:
        pass
    attempts.append(raw)
    problem = None
    for candidate in attempts:
        try:
            return Firmware(nrbf.parse(candidate), path)
        except nrbf.NrbfError as exc:
            problem = problem or exc
    raise FtfwError("not a FuelTech firmware file: %s" % problem)


def load(path):
    with open(path, "rb") as fh:
        return parse(fh.read(), path)
