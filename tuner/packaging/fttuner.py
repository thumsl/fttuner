"""The installed app's program on Windows and macOS, as PyInstaller builds it (fttuner.spec): fttune/app.py."""
import sys

from fttune.app import main

if __name__ == "__main__":
    sys.exit(main())
