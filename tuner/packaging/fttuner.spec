# PyInstaller's recipe for the fttuner app on Windows and macOS (the Linux packages run the system's Python instead:
# linux/build.sh). From the repository's root, with pyinstaller, pystray and Pillow installed:
#
#   FTTUNER_LIBUSB=/path/to/libusb-1.0.dll;/path/to/libusbK.dll  pyinstaller --noconfirm tuner/packaging/fttuner.spec
#
# FTTUNER_LIBUSB names the libusb files the app carries (separated by ; on Windows, : elsewhere): on Windows
# libusb-1.0.dll and libusbK.dll (through which libusb reaches the ECU on FT Manager's own driver), on a Mac
# libusb-1.0.dylib. Makes dist/fttuner (Windows: fttuner.exe and _internal) or dist/fttuner.app (Mac).
import os
import sys
import tempfile

PACKAGING = os.path.dirname(os.path.abspath(SPEC))   # noqa: F821 (PyInstaller gives SPEC)
TUNER = os.path.dirname(PACKAGING)
ROOT = os.path.dirname(TUNER)
sys.path.insert(0, TUNER)
from fttune import __version__  # noqa: E402

WINDOWS, MAC = sys.platform == "win32", sys.platform == "darwin"
KIND = "windows" if WINDOWS else "macos"
marker = os.path.join(tempfile.mkdtemp(), "installed_by")       # how this app was installed (fttune/places.py)
with open(marker, "w") as fh:
    fh.write(KIND + "\n")

libusb = [path for path in os.environ.get("FTTUNER_LIBUSB", "").split(os.pathsep) if path]
missing = [path for path in libusb if not os.path.isfile(path)]
if not libusb or missing:
    raise SystemExit("FTTUNER_LIBUSB has to name the libusb files the app carries (missing: %s)" % (missing or "all"))

a = Analysis(  # noqa: F821
    [os.path.join(PACKAGING, "fttuner.py")],
    pathex=[TUNER, os.path.join(ROOT, "flasher")],
    binaries=[(path, ".") for path in libusb],
    datas=[(os.path.join(TUNER, "fttune", "data"), "fttune/data"),
           (os.path.join(TUNER, "fttune", "web"), "fttune/web"),
           (os.path.join(TUNER, "fttune", "icons"), "fttune/icons"),
           (marker, "fttune")],
    hiddenimports=["fttune.tray", "pystray._win32" if WINDOWS else "pystray._darwin" if MAC else "pystray._xorg"],
    excludes=["tkinter"],
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz, a.scripts, [], exclude_binaries=True, name="fttuner", console=False,
    icon=os.path.join(PACKAGING, "fttuner.icns" if MAC else "fttuner.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="fttuner")  # noqa: F821
if MAC:
    app = BUNDLE(  # noqa: F821
        coll, name="fttuner.app", icon=os.path.join(PACKAGING, "fttuner.icns"), bundle_identifier="br.com.thums.fttuner",
        version=__version__,
        info_plist={"CFBundleName": "fttuner", "CFBundleDisplayName": "fttuner", "CFBundleShortVersionString": __version__,
                    "CFBundleVersion": __version__, "LSUIElement": True,       # in the menu bar, not the Dock
                    "LSMinimumSystemVersion": "11.0", "NSHighResolutionCapable": True},
    )
