"""The real USB link to a FuelTech unit, through libusb (no FuelTech driver needed on macOS).

FT Manager talks to vendor 0x1C5E / product 0x1002, configuration 1, interface 0, with two
pairs of bulk endpoints: 0x01/0x81 for normal traffic and 0x02/0x82 for the USB bridge chip.
Before anything else is sent, the unit's descriptor is read and checked against that layout.
"""
import ctypes
import ctypes.util
import os
import sys
import time

from .transport import Transport, TransportError

VENDOR_ID = 0x1C5E
PRODUCT_ID = 0x1002                 # "FuelTech DashBoard" in FT Manager's driver file: the PowerFT ECUs
KNOWN_PRODUCTS = {0x000C: "WBO2 datalogger", 0x000D: "PRO24 datalogger", 0x1001: "ETC / FISC", 0x1002: "PowerFT ECU",
                  0x1003: "FTDyno", 0x1004: "CAN interface", 0x1009: "device in 'Bootloader' mode"}
REQUIRED_ENDPOINTS = (0x01, 0x81, 0x02, 0x82)
READ_BUFFER = 4096

LIBUSB_PATHS = ("/opt/homebrew/opt/libusb/lib/libusb-1.0.dylib", "/opt/homebrew/lib/libusb-1.0.dylib",
                "/usr/local/opt/libusb/lib/libusb-1.0.dylib", "/usr/local/lib/libusb-1.0.dylib")

ERROR_TIMEOUT, ERROR_NO_DEVICE, ERROR_PIPE, ERROR_ACCESS, ERROR_BUSY = -7, -4, -9, -3, -6
ENDPOINT_KINDS = {0: "control", 1: "isochronous", 2: "bulk", 3: "interrupt"}


class NotFound(TransportError):
    """No FuelTech device of any kind is on the bus: nothing failed, there is nothing to talk to yet."""


class _Version(ctypes.Structure):
    _fields_ = [("major", ctypes.c_uint16), ("minor", ctypes.c_uint16), ("micro", ctypes.c_uint16),
                ("nano", ctypes.c_uint16), ("rc", ctypes.c_char_p), ("describe", ctypes.c_char_p)]


class _DeviceDescriptor(ctypes.Structure):
    _fields_ = [("bLength", ctypes.c_uint8), ("bDescriptorType", ctypes.c_uint8), ("bcdUSB", ctypes.c_uint16),
                ("bDeviceClass", ctypes.c_uint8), ("bDeviceSubClass", ctypes.c_uint8),
                ("bDeviceProtocol", ctypes.c_uint8), ("bMaxPacketSize0", ctypes.c_uint8),
                ("idVendor", ctypes.c_uint16), ("idProduct", ctypes.c_uint16), ("bcdDevice", ctypes.c_uint16),
                ("iManufacturer", ctypes.c_uint8), ("iProduct", ctypes.c_uint8), ("iSerialNumber", ctypes.c_uint8),
                ("bNumConfigurations", ctypes.c_uint8)]


if sys.platform == "darwin":
    INSTALL_LIBUSB = "Install it with:  brew install libusb"
elif sys.platform == "win32":
    INSTALL_LIBUSB = ("Put libusb-1.0.dll (from the libusb release's VS2022\\MS64\\dll folder) in a folder on PATH, "
                      "and give the ECU the WinUSB driver with Zadig.")
else:
    INSTALL_LIBUSB = "Install your system's libusb 1.0 package (libusb on Arch, libusb-1.0-0 on Debian and Ubuntu)."


def bundled():
    """The libusb an installed app carries (PyInstaller unpacks it beside the code, in sys._MEIPASS). On Windows
    libusbK.dll lies beside it, through which libusb reaches a device on the libusb0 driver FT Manager installs."""
    folder = getattr(sys, "_MEIPASS", None)
    if not folder:
        return []
    names = {"win32": ("libusb-1.0.dll",), "darwin": ("libusb-1.0.dylib", "libusb-1.0.0.dylib")}.get(
        sys.platform, ("libusb-1.0.so.0", "libusb-1.0.so"))
    return [os.path.join(folder, name) for name in names]


def load_libusb(paths=None, search=True):
    candidates = bundled() + list(LIBUSB_PATHS if paths is None else paths)
    if search:
        # Windows names the file libusb-1.0.dll, and find_library looks along PATH for the name as given
        for name in ("usb-1.0", "libusb-1.0") if sys.platform == "win32" else ("usb-1.0",):
            found = ctypes.util.find_library(name)
            if found:
                candidates.append(found)
    for path in candidates:
        try:
            lib = ctypes.CDLL(path)
        except OSError:
            continue
        p, i = ctypes.c_void_p, ctypes.c_int
        lib.libusb_init.argtypes, lib.libusb_init.restype = [ctypes.POINTER(p)], i
        lib.libusb_exit.argtypes, lib.libusb_exit.restype = [p], None
        lib.libusb_get_device_list.argtypes = [p, ctypes.POINTER(ctypes.POINTER(p))]
        lib.libusb_get_device_list.restype = ctypes.c_ssize_t
        lib.libusb_free_device_list.argtypes, lib.libusb_free_device_list.restype = [ctypes.POINTER(p), i], None
        lib.libusb_get_device_descriptor.argtypes = [p, ctypes.POINTER(_DeviceDescriptor)]
        lib.libusb_get_device_descriptor.restype = i
        lib.libusb_open.argtypes, lib.libusb_open.restype = [p, ctypes.POINTER(p)], i
        lib.libusb_close.argtypes, lib.libusb_close.restype = [p], None
        lib.libusb_get_configuration.argtypes, lib.libusb_get_configuration.restype = [p, ctypes.POINTER(i)], i
        lib.libusb_set_configuration.argtypes, lib.libusb_set_configuration.restype = [p, i], i
        lib.libusb_claim_interface.argtypes, lib.libusb_claim_interface.restype = [p, i], i
        lib.libusb_release_interface.argtypes, lib.libusb_release_interface.restype = [p, i], i
        lib.libusb_reset_device.argtypes, lib.libusb_reset_device.restype = [p], i
        lib.libusb_clear_halt.argtypes, lib.libusb_clear_halt.restype = [p, ctypes.c_ubyte], i
        lib.libusb_bulk_transfer.argtypes = [p, ctypes.c_ubyte, ctypes.c_char_p, i, ctypes.POINTER(i), ctypes.c_uint]
        lib.libusb_bulk_transfer.restype = i
        lib.libusb_control_transfer.argtypes = [p, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint16,
                                                ctypes.c_char_p, ctypes.c_uint16, ctypes.c_uint]
        lib.libusb_control_transfer.restype = i
        lib.libusb_error_name.argtypes, lib.libusb_error_name.restype = [i], ctypes.c_char_p
        return lib
    raise TransportError("libusb was not found. " + INSTALL_LIBUSB)


def _error(lib, code):
    return lib.libusb_error_name(code).decode("ascii", "replace")


def _enumerate(lib, context):
    """FuelTech devices on the bus as [(product id, device pointer)], plus the list to free afterwards."""
    listing = ctypes.POINTER(ctypes.c_void_p)()
    count = lib.libusb_get_device_list(context, ctypes.byref(listing))
    if count < 0:
        raise TransportError("USB devices could not be listed: %s" % _error(lib, count))
    found = []
    for index in range(count):
        descriptor = _DeviceDescriptor()
        if lib.libusb_get_device_descriptor(listing[index], ctypes.byref(descriptor)) == 0 and \
                descriptor.idVendor == VENDOR_ID:
            found.append((descriptor.idProduct, listing[index]))
    return found, listing


def find_units(lib=None):
    """Product ids of all FuelTech devices currently on the USB bus (nothing is opened)."""
    lib = lib or load_libusb()
    context = ctypes.c_void_p()
    if lib.libusb_init(ctypes.byref(context)) != 0:
        raise TransportError("libusb could not be initialised")
    try:
        found, listing = _enumerate(lib, context)
        lib.libusb_free_device_list(listing, 1)
        return [product for product, _ in found]
    finally:
        lib.libusb_exit(context)


def libusb_version(lib):
    """The libusb in use as "1.0.27.11882", or None where it is too old to say."""
    get = getattr(lib, "libusb_get_version", None)
    if get is None:
        return None
    get.argtypes, get.restype = [], ctypes.POINTER(_Version)
    told = get().contents
    return "%d.%d.%d.%d%s" % (told.major, told.minor, told.micro, told.nano, (told.rc or b"").decode("ascii", "replace"))


def _bcd(number):
    return "%x.%02x" % (number >> 8, number & 0xFF)


def _described(lib, device):
    """What the system says of one device without opening it: {"id": "1c5e:1002", "name" (a FuelTech product's, else
    None), "class", "usb", "release", "bus", "ports"}; None where its descriptor cannot be read."""
    descriptor = _DeviceDescriptor()
    if lib.libusb_get_device_descriptor(device, ctypes.byref(descriptor)) != 0:
        return None
    seen = {"id": "%04x:%04x" % (descriptor.idVendor, descriptor.idProduct),
            "name": KNOWN_PRODUCTS.get(descriptor.idProduct, "FuelTech, unknown product")
            if descriptor.idVendor == VENDOR_ID else None,
            "class": descriptor.bDeviceClass, "usb": _bcd(descriptor.bcdUSB), "release": _bcd(descriptor.bcdDevice),
            "bus": None, "ports": None}
    bus = getattr(lib, "libusb_get_bus_number", None)
    if bus is not None:
        bus.argtypes, bus.restype = [ctypes.c_void_p], ctypes.c_uint8
        seen["bus"] = bus(device)
    ports = getattr(lib, "libusb_get_port_numbers", None)
    if ports is not None:
        ports.argtypes, ports.restype = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.c_int], ctypes.c_int
        path = (ctypes.c_uint8 * 8)()
        count = ports(device, path, len(path))
        seen["ports"] = ".".join(str(path[i]) for i in range(count)) if count > 0 else None
    return seen


def list_devices(lib=None):
    """Every device on the USB bus, as ``_described`` says it, FuelTech's first. Nothing is opened, so a device in
    use by another program, or by this one, is listed all the same."""
    lib = lib or load_libusb()
    context = ctypes.c_void_p()
    if lib.libusb_init(ctypes.byref(context)) != 0:
        raise TransportError("libusb could not be initialised")
    try:
        listing = ctypes.POINTER(ctypes.c_void_p)()
        count = lib.libusb_get_device_list(context, ctypes.byref(listing))
        if count < 0:
            raise TransportError("USB devices could not be listed: %s" % _error(lib, count))
        try:
            found = [seen for seen in (_described(lib, listing[i]) for i in range(count)) if seen is not None]
        finally:
            lib.libusb_free_device_list(listing, 1)
    finally:
        lib.libusb_exit(context)
    return sorted(found, key=lambda seen: (seen["name"] is None, seen["bus"] or 0, seen["ports"] or "", seen["id"]))


def parse_config_descriptor(raw):
    """Decode a USB configuration descriptor into {"configuration": n, "interfaces": {n: [(addr, kind, size)]}}."""
    if len(raw) < 9 or raw[0] != 9 or raw[1] != 2:
        raise ValueError("not a USB configuration descriptor")
    total = raw[2] | (raw[3] << 8)
    if total > len(raw):
        raise ValueError("configuration descriptor is cut short (%d of %d bytes)" % (len(raw), total))
    layout = {"configuration": raw[5], "interfaces": {}}
    pos, interface = 9, None
    while pos + 2 <= total:
        length, kind = raw[pos], raw[pos + 1]
        if length < 2 or pos + length > total:
            raise ValueError("malformed descriptor at offset %d" % pos)
        if kind == 4 and length >= 9:
            interface = raw[pos + 2]
            layout["interfaces"].setdefault(interface, [])
        elif kind == 5 and length >= 7 and interface is not None:
            layout["interfaces"][interface].append(
                (raw[pos + 2], ENDPOINT_KINDS[raw[pos + 3] & 3], raw[pos + 4] | (raw[pos + 5] << 8)))
        pos += length
    return layout


def check_layout(layout):
    """None if the unit has the endpoints FT Manager uses; otherwise what is different."""
    if layout["configuration"] != 1:
        return "the unit offers configuration %d where FT Manager expects configuration 1" % layout["configuration"]
    endpoints = {address: kind for address, kind, _ in layout["interfaces"].get(0, [])}
    wrong = [("0x%02X is missing" % a) if a not in endpoints else ("0x%02X is %s, not bulk" % (a, endpoints[a]))
             for a in REQUIRED_ENDPOINTS if endpoints.get(a) != "bulk"]
    if wrong:
        return "interface 0 does not have the endpoints FT Manager uses: " + ", ".join(wrong)
    return None


class UsbTransport(Transport):
    def __init__(self, lib=None):
        self.lib = lib or load_libusb()
        self.context = ctypes.c_void_p()
        if self.lib.libusb_init(ctypes.byref(self.context)) != 0:
            raise TransportError("libusb could not be initialised")
        self.handle = None
        self.layout = None
        try:
            self._open()
        except TransportError:
            self.lib.libusb_exit(self.context)
            raise

    def _open(self):
        lib = self.lib
        found, listing = _enumerate(lib, self.context)
        try:
            units = [device for product, device in found if product == PRODUCT_ID]
            if not units:
                others = sorted({product for product, _ in found})
                if others:
                    names = ", ".join("0x%04X (%s)" % (p, KNOWN_PRODUCTS.get(p, "unknown")) for p in others)
                    raise TransportError("No FuelTech PowerFT ECU found, but another FuelTech device is connected: "
                                         "%s. This tool only talks to product 0x1002." % names)
                raise NotFound("No FuelTech ECU found on USB. Check the cable; the unit should show up as "
                               "USB device 1C5E:1002.")
            if len(units) > 1:
                raise TransportError("More than one FuelTech ECU is connected. Connect only the one to work on.")
            handle = ctypes.c_void_p()
            code = lib.libusb_open(units[0], ctypes.byref(handle))
            if code != 0:
                hint = " (is another program using it?)" if code in (ERROR_ACCESS, ERROR_BUSY) else ""
                raise TransportError("The ECU was found but could not be opened: %s%s" % (_error(lib, code), hint))
        finally:
            lib.libusb_free_device_list(listing, 1)
        self.handle = handle
        current = ctypes.c_int(0)
        if lib.libusb_get_configuration(handle, ctypes.byref(current)) != 0 or current.value != 1:
            code = lib.libusb_set_configuration(handle, 1)
            if code != 0:
                self.close()
                raise TransportError("Could not select USB configuration 1: %s" % _error(lib, code))
        code = lib.libusb_claim_interface(handle, 0)
        if code != 0:
            self.close()
            hint = " (is another program using the ECU?)" if code in (ERROR_ACCESS, ERROR_BUSY) else ""
            raise TransportError("Could not claim the ECU's USB interface: %s%s" % (_error(lib, code), hint))
        if self.layout is None:
            self.layout = self._read_layout()       # once; reconnecting later sends nothing extra

    def _read_layout(self):
        buffer = ctypes.create_string_buffer(1024)
        # standard GET_DESCRIPTOR(configuration 0) request
        got = self.lib.libusb_control_transfer(self.handle, 0x80, 6, 0x0200, 0, buffer, len(buffer), 1000)
        if got < 9:
            return None
        try:
            return parse_config_descriptor(buffer.raw[:got])
        except ValueError:
            return None

    def layout_problem(self):
        if self.layout is None:
            return "the unit's USB descriptor could not be read"
        return check_layout(self.layout)

    def write(self, endpoint, data, timeout_ms=1000):
        if self.handle is None:
            raise TransportError("not connected")
        data = bytes(data)
        moved = ctypes.c_int(0)
        code = self.lib.libusb_bulk_transfer(self.handle, endpoint & 0x7F, data, len(data), ctypes.byref(moved),
                                             max(1, int(timeout_ms)))
        if code != 0 or moved.value != len(data):
            if code == ERROR_PIPE:
                self.lib.libusb_clear_halt(self.handle, endpoint & 0x7F)
            raise TransportError("USB write to endpoint 0x%02X failed: %s (%d of %d bytes sent)"
                                 % (endpoint, _error(self.lib, code) if code else "short write", moved.value, len(data)))

    def read(self, endpoint, timeout_ms):
        if self.handle is None:
            raise TransportError("not connected")
        buffer = ctypes.create_string_buffer(READ_BUFFER)
        moved = ctypes.c_int(0)
        # a timeout of 0 would mean "wait forever" to libusb
        code = self.lib.libusb_bulk_transfer(self.handle, endpoint | 0x80, buffer, READ_BUFFER, ctypes.byref(moved),
                                             max(1, int(timeout_ms)))
        if code in (0, ERROR_TIMEOUT):
            return buffer.raw[:moved.value]
        if code == ERROR_PIPE:
            self.lib.libusb_clear_halt(self.handle, endpoint | 0x80)
        raise TransportError("USB read from endpoint 0x%02X failed: %s" % (endpoint | 0x80, _error(self.lib, code)))

    def reopen(self, wait_s=10.0):
        """Reconnect; the unit may briefly disappear from the bus while its chips restart."""
        self.close()
        deadline = time.monotonic() + wait_s
        while True:
            try:
                self._open()
                return
            except TransportError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.25)

    def recover(self):
        self.reopen(wait_s=2.0)

    def reset_device(self):
        if self.handle is not None:
            self.lib.libusb_reset_device(self.handle)

    def close(self):
        if self.handle is not None:
            self.lib.libusb_release_interface(self.handle, 0)
            self.lib.libusb_close(self.handle)
            self.handle = None

    def shutdown(self):
        self.close()
        if self.context:
            self.lib.libusb_exit(self.context)
            self.context = None


class TraceTransport(Transport):
    """Writes every transfer to a log, so a session with a real unit can be examined afterwards."""

    def __init__(self, inner, out, clock):
        self.inner, self.out, self.clock = inner, out, clock
        self.started = clock.now()
        self.problem = None             # why the log stopped being written, if it did

    def _log(self, text):
        if self.problem is not None:
            return
        try:
            self.out.write("%9.3f %s\n" % (self.clock.now() - self.started, text))
            self.out.flush()
        except (OSError, ValueError) as exc:    # disk full, file closed: the traffic matters more than its log
            self.problem = str(exc)

    def write(self, endpoint, data, timeout_ms=1000):
        try:
            self.inner.write(endpoint, data, timeout_ms)
        except TransportError as exc:
            self._log("OUT ep%02x FAILED %s" % (endpoint, exc))
            raise
        self._log("OUT ep%02x %4d %s" % (endpoint, len(data), bytes(data).hex()))

    def read(self, endpoint, timeout_ms):
        try:
            data = self.inner.read(endpoint, timeout_ms)
        except TransportError as exc:
            self._log("IN  ep%02x FAILED %s" % (endpoint, exc))
            raise
        if data:
            self._log("IN  ep%02x %4d %s" % (endpoint, len(data), data.hex()))
        return data

    def reopen(self):
        self._log("reopen")
        try:
            self.inner.reopen()
        except TransportError as exc:
            self._log("reopen FAILED %s" % exc)
            raise

    def recover(self):
        self._log("recover")
        try:
            self.inner.recover()
        except TransportError as exc:
            self._log("recover FAILED %s" % exc)
            raise

    def reset_device(self):
        self._log("reset device")
        self.inner.reset_device()

    def close(self):
        self._log("close")
        self.inner.close()
