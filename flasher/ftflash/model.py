"""What the ECU tells us about itself, decoded the same way FT Manager decodes it.

The field-by-field rules (which fields exist from which bootloader version, what happens to
truncated replies) follow FTManager_Bll.FTBootloader.BootloaderInfo and
FTManager_USB.Model.StatusInfo / UsbStatusInfo exactly; tests compare against their output.
"""

VALID_PRODUCT_IDS = (450, 500, 501, 550, 551, 600, 601)
PRODUCT_NAMES = {450: "FT450", 500: "FT500", 501: "FT500 LITE", 550: "FT550", 551: "FT550 LITE", 600: "FT600",
                 601: "FT600 LITE"}

# BootloaderInfo.FT_CLASS
FT_CLASS_UNKNOWN, FT500_CLASS, FT600_CLASS, FT550_CLASS, FT450_CLASS = 1, 2, 3, 4, 5

# Device.BootUpdaterProgressEnum: what a bootloader-updater program reports while it runs
UPDATER_OFF, UPDATER_CRC_ERROR, UPDATER_ERASING, UPDATER_WRITING, UPDATER_VERIFYING = 0, 1, 2, 3, 4
UPDATER_FINISHED_SUCCESS, UPDATER_FINISHED_ERROR, UPDATER_UNAVAILABLE = 5, 6, 255
UPDATER_STATE_NAMES = {0: "off", 1: "CRC error", 2: "erasing", 3: "writing", 4: "verifying", 5: "finished",
                       6: "finished with error", 255: "unavailable"}

LANGUAGES = {0: "PT", 1: "EN", 2: "ES"}

# UsbStatusInfo.UsbProcessorIdEnum
USB_PIC, USB_ARM, USB_ARM_LPC5514 = 0, 1, 2
USB_PROCESSOR_NAMES = {0: "PIC18", 1: "ARM", 2: "ARM LPC5514"}


def _u16(data, pos):
    return (data[pos] << 8) | data[pos + 1]


def _serial(data, pos, size=17):
    """17 characters, shown as 6.7.4 groups like FT Manager does."""
    text = ""
    for _ in range(size):
        if pos >= len(data):
            break
        text += chr(data[pos])
        pos += 1
        if len(text) in (6, 14):
            text += "."
    return text, pos


def version_text(number):
    """57200 -> '5.72', 57201 -> '5.72.01', 198 -> '1.98' (bootloader and USB chip versions)."""
    if number >= 10000:
        text = "%d.%02d" % (number // 10000, (number // 100) % 100)
        return text + (".%02d" % (number % 100) if number % 100 else "")
    return "%d.%02d" % (number // 100, number % 100)


class BootInfo:
    """Reply to 'identify' from a chip that is sitting in its bootloader."""

    def __init__(self):
        self.ci = 0
        self.boot_version = 0
        self.page_count = 0
        self.line_count = 0
        self.line_size = 0
        self.password = 0
        self.language = 0
        self.version_main = 0
        self.version_hardware = 0
        self.product_id = 500
        self.product_var = 0
        self.serial = ""
        self.version_ci = 0
        self.ft_class = FT500_CLASS

    @classmethod
    def parse(cls, payload):
        n = len(payload)
        if n < 11:
            raise ValueError("bootloader identify reply too short (%d bytes)" % n)
        info = cls()
        pos = 1                                     # byte 0 is the ACK
        ci = _u16(payload, pos)
        info.ci = ci if ci <= 9 else 0
        info.boot_version = _u16(payload, pos + 2)
        info.page_count = _u16(payload, pos + 4)
        info.line_count = _u16(payload, pos + 6)
        info.line_size = _u16(payload, pos + 8)
        pos += 10
        if n >= 19:
            info.password = int.from_bytes(payload[pos:pos + 8], "big", signed=True)
            pos += 8
        if info.boot_version in (256, 0xFFFF):
            info.boot_version = 100
        if info.boot_version >= 160 and n >= 45:
            info.language = payload[pos]
            info.version_main = _u16(payload, pos + 1)
            info.version_hardware = _u16(payload, pos + 3)
            info.product_id = _u16(payload, pos + 5)
            info.product_var = _u16(payload, pos + 7)
            info.serial, pos = _serial(payload, pos + 9)
        if info.boot_version >= 161 and n >= 47:
            info.version_ci = _u16(payload, pos)
            pos += 2
            if info.version_ci == 0xFFFF:
                info.version_ci = 0
        if info.boot_version >= 190 and n >= 48:
            if 1 <= payload[pos] <= 5:
                info.ft_class = payload[pos]
        if info.product_id not in VALID_PRODUCT_IDS:
            info.product_id = 500
            info.ft_class = FT500_CLASS
        return info


class StatusInfo:
    """Reply to 'status' from the running firmware (or from a bootloader-updater program)."""

    def __init__(self):
        self.compat = self.version = self.version_ecu = self.version_ui = 0
        self.boot_ecu = self.boot_ui = self.product_id = self.language = 0
        self.hardware_ecu = self.hardware_ui = 0
        self.serial = ""
        self.product_var = self.memory_var = 0
        self.crc_ecu = self.crc_ui = 0
        self.updater_state = UPDATER_OFF
        self.fw_first = self.fw_conv = self.fw_beta = self.fw_factdef = 0

    @property
    def ft_class(self):
        for low, high, value in ((400, 500, 450), (500, 550, 500), (550, 600, 550), (600, 700, 600)):
            if low <= self.product_id < high:
                return value
        return 0

    def datalogger_size(self):
        """Bytes of datalogger memory including its header (GetDataloggerMemorySize(true))."""
        return (65534 if self.memory_var == 1 else 32768) * 256

    @classmethod
    def parse(cls, payload):
        n = len(payload)
        if n < 37:
            return None
        s = cls()
        (s.compat, s.version, s.version_ecu, s.version_ui, s.boot_ecu, s.boot_ui, s.product_id, s.language,
         s.hardware_ecu, s.hardware_ui) = [_u16(payload, i) for i in range(0, 20, 2)]
        s.serial, pos = _serial(payload, 20)
        if n > pos + 1:
            s.product_var = _u16(payload, pos)
            pos += 2
        if n > pos + 1:
            s.memory_var = _u16(payload, pos)
            pos += 2
        if n > pos + 3:
            s.crc_ecu = int.from_bytes(payload[pos:pos + 4], "big", signed=True)
            pos += 4
        if n > pos + 3:
            s.crc_ui = int.from_bytes(payload[pos:pos + 4], "big", signed=True)
            pos += 4
        if n > pos:
            if payload[pos] in UPDATER_STATE_NAMES:
                s.updater_state = payload[pos]
            pos += 1
        for name in ("fw_first", "fw_conv", "fw_beta", "fw_factdef"):
            if n > pos + 1:
                setattr(s, name, _u16(payload, pos))
                pos += 2
        return s


# RealTimeValues.UpdateRealTime_V0..V14: where each layout version of the firmware's real-time
# packet keeps "ActiveAdjust", the map slot in use (counted from 0). The layout version is the
# packet's first field.
ACTIVE_MAP_OFFSET = {0: 22, 1: 22, 2: 22, 3: 22, 4: 22, 5: 22, 6: 22, 7: 22, 8: 22,
                     9: 18, 10: 26, 11: 30, 12: 30, 13: 34, 14: 38}


def active_map_slot(payload):
    """Which map slot is in use (0 = the first), from one real-time packet of the running firmware.

    None if the packet is cut short or has a layout version FT Manager 5.72 does not know.
    """
    if len(payload) < 2:
        return None
    offset = ACTIVE_MAP_OFFSET.get(_u16(payload, 0))
    if offset is None or len(payload) < offset + 2:
        return None
    return _u16(payload, offset)


class UsbStatus:
    """Reply of the USB bridge chip on the second endpoint pair."""

    def __init__(self):
        self.version = 0
        self.voltage = 0.0
        self.processor = USB_PIC
        self.boot_version = 0

    @classmethod
    def parse(cls, payload):
        n = len(payload)
        u = cls()
        pos = 1                                     # byte 0 is the ACK
        if n > 2:
            u.version = int.from_bytes(payload[pos:pos + 2], "big", signed=True)
            pos += 2
        if n > 4:
            u.voltage = _u16(payload, pos) * 8192.0 / 1023000.0
            pos += 2
        if n > 5:
            if payload[pos] in USB_PROCESSOR_NAMES:
                u.processor = payload[pos]
            pos += 1
        if n > 7:
            u.boot_version = int.from_bytes(payload[pos:pos + 2], "big", signed=True)
        return u
