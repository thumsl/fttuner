"""Firmware files for the tests, written by our own code.

A .ftfw is FT Manager's BootloaderFTFW object as .NET's BinaryFormatter writes it (MS-NRBF),
usually wrapped in AES-256-CBC (see ftflash/ftfw.py). This module writes such files from a
plain description: the stream records in the order BinaryFormatter puts them, and the cipher
in pure Python, so that it runs wherever the tests run. It writes only what these files hold.

FT550 has the layout of the real FT550 file (8 images, 3 chips, 3 display languages) with
tiny synthetic contents: image bytes (i*131 + seed*17 + (i>>8)*7) & 0xFF.
"""
import atexit
import os
import shutil
import struct
import tempfile
from array import array
from collections import deque

from ftflash import ftfw

ECU, DASH, USB, CAN = 1, 2, 3, 4                         # BootloaderInfo.DeviceType
PPC5644A, PPC5645S, ARM = 1, 3, 5                        # BootloaderInfo.CiType


def filler(n, seed):
    """Deterministic image bytes."""
    return bytes((i * 131 + seed * 17 + (i >> 8) * 7) & 0xFF for i in range(n))


def image(name, file_name, dev, ci, version, length, seed, boot_updater=False, language="|PT|EN|ES|",
          start=0x10000, end_delay=300, xtea_old=False):
    return {"name": name, "file_name": file_name, "dev": dev, "ci": ci, "version": version,
            "boot_updater": boot_updater, "language": language, "start_delay": 300, "end_delay": end_delay,
            "xtea_old": xtea_old, "start": start, "length": length, "seed": seed, "crc16": 3000 + seed,
            "crc32": 100000 + seed, "crc32_inv": -200000 - seed, "crc_block": 1024}


FT550 = {
    "ftfw_version": 0, "nome": "FT550", "serial": "", "version": 57200, "fw_can": False,
    "product_id": 550, "product_var": 0, "model_id": 640,
    "files": [
        image("USB BootUpdater", "FT550_USB_BootUpdater_v2.40.elf", USB, ARM, 235, 1024, 1, boot_updater=True,
              start=0x6800, end_delay=3000, xtea_old=True),
        image("USB", "FT550_USBBridge_v2.40.elf", USB, ARM, 240, 2048, 2, start=0x6800, xtea_old=True),
        image("Bootloader ECU", "FT550_ECU_BootUpdater_v1.98.elf", ECU, PPC5644A, 198, 4096, 3,
              boot_updater=True, end_delay=3000, xtea_old=True),
        image("Bootloader Interface", "FT550_DASH_BootUpdater_v1.98.elf", DASH, PPC5645S, 198, 3072, 4,
              boot_updater=True, end_delay=3000, xtea_old=True),
        image("Interface PT", "FT550_DASH_PT.elf", DASH, PPC5645S, 57200, 8192, 5, language="|PT|"),
        image("Interface EN", "FT550_DASH_EN.elf", DASH, PPC5645S, 57200, 8192, 6, language="|EN|"),
        image("Interface ES", "FT550_DASH_ES.elf", DASH, PPC5645S, 57200, 8192, 7, language="|ES|"),
        image("FT550_ECU", "FT550_ECU.elf", ECU, PPC5644A, 57200, 6144, 8),
    ],
}

# A module on the CAN network: the file says so (FwCAN), and its one image goes to the CAN device type.
CAN_MODULE = {
    "ftfw_version": 0, "nome": "CAN module", "serial": "", "version": 100, "fw_can": True,
    "product_id": 0, "product_var": 0, "model_id": 0,
    "files": [image("CAN module", "can_module.elf", CAN, 0, 100, 1024, 9)],
}


# ---- MS-NRBF -------------------------------------------------------------------------------

LIBRARY = "FTManager_Bll, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null"
FTFW_CLASS = "FTManager_Bll.FTBootloader.BootloaderFTFW"
MEMORY_FILE_CLASS = "FTManager_Bll.FTBootloader.BootloaderMemoryFile"
LIST_CLASS = "System.Collections.Generic.List`1[[%s, %s]]" % (MEMORY_FILE_CLASS, LIBRARY)

# BinaryTypeEnumeration
PRIMITIVE, STRING, SYSTEM_CLASS, CLASS, PRIMITIVE_ARRAY = 0, 1, 3, 4, 7
# PrimitiveTypeEnumeration, and how each is packed
BOOLEAN, BYTE, INT32, UINT16, UINT32 = 1, 2, 8, 14, 15
PACKED = {BOOLEAN: "<?", BYTE: "<B", INT32: "<i", UINT16: "<H", UINT32: "<I"}


def _backing(name):
    return "<%s>k__BackingField" % name


class Class:
    """A .NET class as the stream describes it: name, members (name, kind) in order, where it lives."""

    def __init__(self, name, members, system=False, value_type=False):
        self.name, self.members, self.system, self.value_type = name, members, system, value_type


def _enum(name):
    return Class(name, [("value__", (PRIMITIVE, INT32))], value_type=True)


DEVICE_TYPE = _enum("FTManager_Bll.FTBootloader.BootloaderInfo+DeviceType")
CI_TYPE = _enum("FTManager_Bll.FTBootloader.BootloaderInfo+CiType")

FTFW = Class(FTFW_CLASS, [
    (_backing("FtfwVersion"), (PRIMITIVE, INT32)), (_backing("Nome"), (STRING,)), (_backing("Serial"), (STRING,)),
    (_backing("Version"), (PRIMITIVE, INT32)), (_backing("MemoryMapList"), (SYSTEM_CLASS, LIST_CLASS)),
    (_backing("FwCAN"), (PRIMITIVE, BOOLEAN)), (_backing("ProductID"), (PRIMITIVE, UINT16)),
    (_backing("ProductVar"), (PRIMITIVE, UINT16)), (_backing("ModelID"), (PRIMITIVE, UINT16)),
    (_backing("Path"), (STRING,))])

LIST = Class(LIST_CLASS, [("_items", (CLASS, MEMORY_FILE_CLASS + "[]")), ("_size", (PRIMITIVE, INT32)),
                          ("_version", (PRIMITIVE, INT32))], system=True)

MEMORY_FILE = Class(MEMORY_FILE_CLASS, [
    (_backing("Name"), (STRING,)), (_backing("FileName"), (STRING,)),
    (_backing("DevType"), (CLASS, DEVICE_TYPE.name)), (_backing("CiType"), (CLASS, CI_TYPE.name)),
    (_backing("MemoryAddress"), (PRIMITIVE_ARRAY, UINT32)), (_backing("MemoryValue"), (PRIMITIVE_ARRAY, BYTE)),
    (_backing("Crc16_MemoryValue"), (PRIMITIVE_ARRAY, BYTE)), (_backing("Crc32_MemoryValue"), (PRIMITIVE_ARRAY, BYTE)),
    (_backing("Crc32_Inv_MemoryValue"), (PRIMITIVE_ARRAY, BYTE)), (_backing("Crc16"), (PRIMITIVE, UINT16)),
    (_backing("Crc32"), (PRIMITIVE, INT32)), (_backing("Crc32_Inv"), (PRIMITIVE, INT32)),
    (_backing("StartDelay"), (PRIMITIVE, INT32)), (_backing("EndDelay"), (PRIMITIVE, INT32)),
    (_backing("Language"), (STRING,)), (_backing("BootUpdater"), (PRIMITIVE, BOOLEAN)),
    (_backing("Version"), (PRIMITIVE, UINT16)), (_backing("XTEA_OldPass"), (PRIMITIVE, BOOLEAN))])


class Object:
    def __init__(self, cls, values):
        assert len(values) == len(cls.members)
        self.cls, self.values = cls, values


class ObjectArray:
    """An array of objects of one library class, as a List<T> keeps them: unused places are null."""

    def __init__(self, item_class, items):
        self.item_class, self.items = item_class, items


def _text(value):
    """A length-prefixed UTF-8 string: the length seven bits at a time, lowest first."""
    raw = value.encode("utf-8")
    n, prefix = len(raw), bytearray()
    while True:
        prefix.append((n & 0x7F) | (0x80 if n > 0x7F else 0))
        n >>= 7
        if not n:
            return bytes(prefix) + raw


class _Writer:
    """Records in BinaryFormatter's order: every object gets the next id when it is first met (a value
    type inline, with its id negated); objects that are referred to are written after the one that refers
    to them, first met first written; a class is described in full once, then named by that object's id."""

    def __init__(self):
        self.out = bytearray()
        self.last_id = 0
        self.library = None
        self.described = {}
        self.later = deque()

    def new_id(self):
        self.last_id += 1
        return self.last_id

    def library_id(self):
        if self.library is None:
            self.library = self.new_id()
            self.out += b"\x0c" + struct.pack("<i", self.library) + _text(LIBRARY)
        return self.library

    def object(self, obj, object_id):
        cls = obj.cls
        if cls.name in self.described:
            self.out += b"\x01" + struct.pack("<ii", object_id, self.described[cls.name])
        else:
            self.described[cls.name] = object_id
            extras = bytearray()
            for _, kind in cls.members:
                if kind[0] in (PRIMITIVE, PRIMITIVE_ARRAY):
                    extras.append(kind[1])
                elif kind[0] == SYSTEM_CLASS:
                    extras += _text(kind[1])
                elif kind[0] == CLASS:
                    extras += _text(kind[1]) + struct.pack("<i", self.library_id())
            library = None if cls.system else self.library_id()
            self.out += (b"\x04" if cls.system else b"\x05") + struct.pack("<i", object_id) + _text(cls.name)
            self.out += struct.pack("<i", len(cls.members)) + b"".join(_text(name) for name, _ in cls.members)
            self.out += bytes(kind[0] for _, kind in cls.members) + extras
            if library is not None:
                self.out += struct.pack("<i", library)
        for (_, kind), value in zip(cls.members, obj.values):
            self.member(kind, value)

    def member(self, kind, value):
        if kind[0] == PRIMITIVE:
            self.out += struct.pack(PACKED[kind[1]], value)
        elif value is None:
            self.out += b"\x0a"
        elif kind[0] == STRING:
            self.out += b"\x06" + struct.pack("<i", self.new_id()) + _text(value)
        elif isinstance(value, Object) and value.cls.value_type:
            self.object(value, -self.new_id())
        else:
            object_id = self.new_id()
            self.later.append((object_id, value))
            self.out += b"\x09" + struct.pack("<i", object_id)

    def nulls(self, n):
        if n == 1:
            self.out += b"\x0a"
        elif 1 < n < 256:
            self.out += b"\x0d" + bytes([n])
        elif n:
            self.out += b"\x0e" + struct.pack("<i", n)

    def referred(self, object_id, value):
        if isinstance(value, Object):
            self.object(value, object_id)
        elif isinstance(value, bytes):
            self.out += b"\x0f" + struct.pack("<ii", object_id, len(value)) + bytes([BYTE]) + value
        elif isinstance(value, array) and value.typecode == "I":
            self.out += b"\x0f" + struct.pack("<ii", object_id, len(value)) + bytes([UINT32])
            self.out += struct.pack("<%dI" % len(value), *value)
        elif isinstance(value, ObjectArray):
            self.out += b"\x07" + struct.pack("<iBii", object_id, 0, 1, len(value.items)) + bytes([CLASS])
            self.out += _text(value.item_class) + struct.pack("<i", self.library_id())
            empty = 0
            for item in value.items:
                if item is None:
                    empty += 1
                    continue
                self.nulls(empty)
                empty = 0
                self.member((CLASS, value.item_class), item)
            self.nulls(empty)
        else:
            raise TypeError("nothing here writes a %s" % type(value).__name__)


def _memory_file(m):
    seed, length = m["seed"], m["length"]
    crc_block = m["crc_block"]
    return Object(MEMORY_FILE, [
        m["name"], m["file_name"], Object(DEVICE_TYPE, [m["dev"]]), Object(CI_TYPE, [m["ci"]]),
        array("I", range(m["start"], m["start"] + length)), filler(length, seed), None,
        filler(crc_block, seed + 100) if crc_block else None, filler(crc_block, seed + 200) if crc_block else None,
        m["crc16"], m["crc32"], m["crc32_inv"], m["start_delay"], m["end_delay"], m["language"], m["boot_updater"],
        m["version"], m["xtea_old"]])


def _capacity(n):
    """What a List<T> that had n items added one by one keeps room for."""
    room = 0
    while room < n:
        room = max(4, room * 2)
    return room


def stream(fw):
    """The BinaryFormatter stream of a BootloaderFTFW holding ``fw`` (a description like FT550)."""
    files = [_memory_file(m) for m in fw["files"]]
    items = ObjectArray(MEMORY_FILE_CLASS, files + [None] * (_capacity(len(files)) - len(files)))
    root = Object(FTFW, [fw["ftfw_version"], fw["nome"], fw["serial"], fw["version"],
                         Object(LIST, [items, len(files), len(files)]), fw["fw_can"], fw["product_id"],
                         fw["product_var"], fw["model_id"], None])
    w = _Writer()
    root_id = w.new_id()
    w.out += b"\x00" + struct.pack("<iiii", root_id, -1, 1, 0)
    w.object(root, root_id)
    while w.later:
        w.referred(*w.later.popleft())
    w.out += b"\x0b"
    return bytes(w.out)


# ---- AES-256-CBC (FIPS-197, NIST SP 800-38A), encryption only --------------------------------

def _xtime(a):
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else a << 1


def _make_sbox():
    """FIPS-197 5.1.1: the multiplicative inverse in GF(2^8), then the affine transformation."""
    sbox = [0x63] * 256
    p = q = 1
    while True:
        p ^= _xtime(p)                              # p * 3
        q ^= q << 1                                 # q / 3
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        x = q
        for shift in range(1, 5):
            x ^= ((q << shift) | (q >> (8 - shift))) & 0xFF
        sbox[p] = x ^ 0x63
        if p == 1:
            return sbox


SBOX = _make_sbox()
_T0 = [(_xtime(s) << 24) | (s << 16) | (s << 8) | (_xtime(s) ^ s) for s in SBOX]
_T1 = [((t >> 8) | (t << 24)) & 0xFFFFFFFF for t in _T0]
_T2 = [((t >> 16) | (t << 16)) & 0xFFFFFFFF for t in _T0]
_T3 = [((t >> 24) | (t << 8)) & 0xFFFFFFFF for t in _T0]


def _sub_word(w):
    return (SBOX[w >> 24] << 24) | (SBOX[(w >> 16) & 0xFF] << 16) | (SBOX[(w >> 8) & 0xFF] << 8) | SBOX[w & 0xFF]


def _expand_key(key):
    """FIPS-197 5.2 for a 256-bit key: 15 round keys of four words."""
    assert len(key) == 32
    w = list(struct.unpack(">8I", key))
    rcon = 1
    for i in range(8, 60):
        t = w[i - 1]
        if i % 8 == 0:
            t = _sub_word(((t << 8) | (t >> 24)) & 0xFFFFFFFF) ^ (rcon << 24)
            rcon = _xtime(rcon)
        elif i % 8 == 4:
            t = _sub_word(t)
        w.append(w[i - 8] ^ t)
    return w


def _encrypt_block(w, s0, s1, s2, s3):
    s0, s1, s2, s3 = s0 ^ w[0], s1 ^ w[1], s2 ^ w[2], s3 ^ w[3]
    for r in range(4, 56, 4):
        s0, s1, s2, s3 = (
            _T0[s0 >> 24] ^ _T1[(s1 >> 16) & 0xFF] ^ _T2[(s2 >> 8) & 0xFF] ^ _T3[s3 & 0xFF] ^ w[r],
            _T0[s1 >> 24] ^ _T1[(s2 >> 16) & 0xFF] ^ _T2[(s3 >> 8) & 0xFF] ^ _T3[s0 & 0xFF] ^ w[r + 1],
            _T0[s2 >> 24] ^ _T1[(s3 >> 16) & 0xFF] ^ _T2[(s0 >> 8) & 0xFF] ^ _T3[s1 & 0xFF] ^ w[r + 2],
            _T0[s3 >> 24] ^ _T1[(s0 >> 16) & 0xFF] ^ _T2[(s1 >> 8) & 0xFF] ^ _T3[s2 & 0xFF] ^ w[r + 3])
    s = SBOX
    return ((s[s0 >> 24] << 24 | s[(s1 >> 16) & 0xFF] << 16 | s[(s2 >> 8) & 0xFF] << 8 | s[s3 & 0xFF]) ^ w[56],
            (s[s1 >> 24] << 24 | s[(s2 >> 16) & 0xFF] << 16 | s[(s3 >> 8) & 0xFF] << 8 | s[s0 & 0xFF]) ^ w[57],
            (s[s2 >> 24] << 24 | s[(s3 >> 16) & 0xFF] << 16 | s[(s0 >> 8) & 0xFF] << 8 | s[s1 & 0xFF]) ^ w[58],
            (s[s3 >> 24] << 24 | s[(s0 >> 16) & 0xFF] << 16 | s[(s1 >> 8) & 0xFF] << 8 | s[s2 & 0xFF]) ^ w[59])


def aes256_cbc_encrypt(key, iv, data):
    """AES-256-CBC of whole 16-byte blocks, no padding."""
    assert len(iv) == 16 and len(data) % 16 == 0
    w = _expand_key(key)
    prev = struct.unpack(">4I", iv)
    words = struct.unpack(">%dI" % (len(data) // 4), data)
    out = []
    for i in range(0, len(words), 4):
        prev = _encrypt_block(w, words[i] ^ prev[0], words[i + 1] ^ prev[1], words[i + 2] ^ prev[2],
                              words[i + 3] ^ prev[3])
        out.extend(prev)
    return struct.pack(">%dI" % len(out), *out)


def encrypt_container(plain):
    """What FT Manager's EncDec.Encrypt makes of ``plain``: PKCS#7 padding, then AES-256-CBC with its key."""
    pad = 16 - len(plain) % 16
    key, iv = ftfw._derive_key_iv()
    return aes256_cbc_encrypt(key, iv, bytes(plain) + bytes([pad]) * pad)


# ---- files on disk, written once per test run ----------------------------------------------

FILES = {"ft550.ftfw": (FT550, False), "ft550_plain.ftfw": (FT550, True), "can_module.ftfw": (CAN_MODULE, False)}
_folder = []


def path(name="ft550.ftfw"):
    """One of FILES, written on first use into a temporary folder that lasts as long as the test run."""
    if not _folder:
        _folder.append(tempfile.mkdtemp(prefix="ftflash-firmware-"))
        atexit.register(shutil.rmtree, _folder[0], True)
    target = os.path.join(_folder[0], name)
    if not os.path.exists(target):
        fw, plain = FILES[name]
        with open(target, "wb") as fh:
            fh.write(stream(fw) if plain else encrypt_container(stream(fw)))
    return target
