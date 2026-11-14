"""Flash geometry as FT Manager sees it: page numbers, line sizes and checksum slots.

Everything here mirrors FTManager_Bll.FTBootloader.BootloaderUtils and the constants in
FTManager_USB.Device, including results that look odd (an address at the very top of the
PowerPC map gives page 0). What a page number means is decided by the chip's bootloader,
so the only safe thing is to send exactly the numbers FT Manager would send.
"""

# BootloaderInfo.DeviceType: which chip a request is addressed to
PC, ECU, DASH, USB, CAN = 0, 1, 2, 3, 4

# BootloaderInfo.CiType: processor families
UNKNOWN, PPC5644A, PIC32, PPC5645S, PIC18, ARM, PPC5746B, ARM_S32, ARM_LPC5514, S12X = range(10)

CI_NAMES = ["unknown", "PPC5644A", "PIC32", "PPC5645S", "PIC18", "ARM", "PPC5746B", "ARM_S32", "ARM_LPC5514", "S12X"]
DEVICE_NAMES = ["PC", "ECU", "DASH", "USB", "CAN"]

_PPC_MAP = (0x10000, 0x20000, 0x40000, 0x80000, 0x100000, 0x200000, 0x300000, 0x400000)

_PPC5746B_PAGES = (
    (0, ((16302080, 16318463), (6356992, 6422527), (16515072, 16547839), (16547840, 16580607), (16646144, 16711679))),
    (1, ((4210688, 4227071), (6422528, 6488063), (16580608, 16613375), (16613376, 16646143), (16711680, 16777215))),
    (2, ((16318464, 16383999),)),
    (3, ((16384000, 16449535),)),
    (4, ((16252928, 16269311),)),
    (5, ((16269312, 16285695),)),
    (6, ((16777216, 18087935),)),
    (7, ((18087936, 19398655),)),
)

_LINE_SIZE = {PPC5644A: 1024, PPC5645S: 1024, PIC32: 512, PIC18: 64, ARM: 64, ARM_LPC5514: 32, ARM_S32: 1024, S12X: 512}

_ERASE_TIMEOUT_MS = {PIC32: 300, PIC18: 1000, ARM: 300, ARM_LPC5514: 300}

_CRC_INDEX = {PPC5645S: 2096128, ARM: 129032, ARM_LPC5514: 130568, PIC18: 16320}

NO_PAGE = 0xFFFF        # what FT Manager computes for a PowerPC address below 0x10000


def _pic32_address(address):
    """PIC32 images use KSEG addresses; FT Manager keeps only the low 24 bits of those."""
    if 0xBD000000 <= address < 0xBD080000 or 0x9D000000 <= address < 0x9D080000:
        return address & 0x00FFFFFF
    return address


def get_page(dev, ci, address):
    if ci in (PPC5644A, PPC5645S):
        for i, limit in enumerate(_PPC_MAP):
            if address < limit:
                return (i - 1) & 0xFFFF
        return 0
    if ci == PPC5746B:
        for page, ranges in _PPC5746B_PAGES:
            if any(lo <= address <= hi for lo, hi in ranges):
                return page
        return 0
    if ci == PIC32:
        return (_pic32_address(address) // 4096) & 0xFFFF
    if ci == ARM:
        return (address // 2048) & 0xFFFF
    if ci == PIC18:
        return 1 if dev == USB else (address // 64) & 0xFFFF
    if ci == ARM_S32:
        return (address // 4096) & 0xFFFF
    if ci == ARM_LPC5514:
        return (address // 512) & 0xFFFF
    return 0


def line_size(ci):
    return _LINE_SIZE.get(ci, 0)


def page_start(ci, page):
    """Offset FT Manager restarts from after re-erasing ``page`` (BootloaderUtils.GetPageStartIndex)."""
    if ci in (PPC5644A, PPC5645S):
        return _PPC_MAP[page]
    if ci == PIC32:
        return (page * 4096) & 0xFFFF
    if ci in (PIC18, ARM, ARM_S32):
        return page * line_size(ci)
    if ci == ARM_LPC5514:
        return page * 512
    return 0


def pages_between(dev, ci, start, end):
    """Page numbers FT Manager erases for the address range start..end (both inclusive)."""
    first, last = get_page(dev, ci, start), get_page(dev, ci, end)
    if ci in (PPC5644A, PPC5645S) and NO_PAGE in (first, last):
        raise ValueError("address range 0x%X..0x%X starts below the application area" % (start, end))
    return list(range(first, last + 1))


def crc_index(ci, boot_version):
    """Address of the checksum slot written after an image, 0 when the chip type has none."""
    if ci == PPC5644A:
        return 1047552 if boot_version < 200 else 4193280
    return _CRC_INDEX.get(ci, 0)


def erase_timeout_ms(ci):
    return _ERASE_TIMEOUT_MS.get(ci, 15000)
