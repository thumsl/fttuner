"""The USB protocol code (packet framing, the libusb link) lives in the flasher next door.

Importing this module makes ``ftflash`` importable. Both projects sit side by side in one folder.
"""
import os
import sys

FLASHER = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "flasher")
if FLASHER not in sys.path:
    sys.path.insert(0, FLASHER)
