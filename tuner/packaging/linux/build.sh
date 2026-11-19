#!/bin/bash
# Build fttuner's Linux packages: a .deb (Debian, Ubuntu, Mint) and an .rpm (Fedora, openSUSE). Both are for any
# processor: they run the system's Python 3, with its PyGObject and AyatanaAppIndicator for the tray, Pillow and
# libusb, and carry fttune's code and pystray (in /opt/fttuner/vendor). They set the udev rule that lets the user at
# the computer reach a FuelTech ECU, and put fttuner among the applications. Needs dpkg-deb and rpmbuild, and pip.
#
#   tuner/packaging/linux/build.sh [OUT]      -> OUT/fttuner-linux.deb, OUT/fttuner-linux.rpm (OUT: dist)
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
TUNER=$(dirname "$(dirname "$HERE")")
ROOT=$(dirname "$TUNER")
mkdir -p "${1:-$ROOT/dist}"
OUT=$(cd "${1:-$ROOT/dist}" && pwd)
VERSION=$(python3 -I -c "import sys; sys.path.insert(0, '$TUNER'); import fttune; print(fttune.__version__)")
PYSTRAY=0.19.5
SUMMARY="FuelTech ECU tuning: the program behind tuner.thums.com.br"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

python3 -m pip download --quiet --no-deps --only-binary :all: -d "$WORK/wheels" "pystray==$PYSTRAY"
python3 -m zipfile -e "$WORK"/wheels/pystray-*.whl "$WORK/vendor"

stage() {                               # the files a package installs, under $WORK/$1; $1: deb or rpm
  local root="$WORK/$1" opt="$WORK/$1/opt/fttuner"
  mkdir -p "$opt/tuner/bin" "$opt/flasher" "$root/usr/bin" "$root/usr/share/applications" \
    "$root/usr/share/icons/hicolor/256x256/apps" "$root/usr/lib/udev/rules.d"
  cp -r "$TUNER/fttune" "$opt/tuner/"
  cp -r "$ROOT/flasher/ftflash" "$opt/flasher/"
  cp -r "$WORK/vendor" "$opt/vendor"
  find "$opt" -name __pycache__ -prune -exec rm -rf {} +
  printf '%s\n' "$1" > "$opt/tuner/fttune/installed_by"    # how it was installed (fttune/places.py)
  install -m 755 "$TUNER/bin/fttune" "$TUNER/bin/fttune-app" "$opt/tuner/bin/"
  install -m 755 "$HERE/fttuner" "$root/usr/bin/fttuner"
  install -m 644 "$HERE/fttuner.desktop" "$root/usr/share/applications/fttuner.desktop"
  install -m 644 "$TUNER/fttune/icons/fttuner.png" "$root/usr/share/icons/hicolor/256x256/apps/fttuner.png"
  install -m 644 "$HERE/70-fueltech.rules" "$root/usr/lib/udev/rules.d/70-fueltech.rules"
  chmod -R u+rwX,go+rX,go-w "$root"
}

# what both packages do once installed, and before they are removed
POSTINST='python3 -m compileall -q /opt/fttuner >/dev/null 2>&1 || true
if command -v udevadm >/dev/null 2>&1; then
  udevadm control --reload-rules >/dev/null 2>&1 || true
  udevadm trigger --subsystem-match=usb --attr-match=idVendor=1c5e >/dev/null 2>&1 || true
fi'
PRERM='find /opt/fttuner -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true'

# ---- deb ----------------------------------------------------------------------------------------------------------
stage deb
mkdir -p "$WORK/deb/DEBIAN"
cat > "$WORK/deb/DEBIAN/control" <<EOF
Package: fttuner
Version: $VERSION
Architecture: all
Maintainer: fttuner <https://github.com/thumsl/fttuner>
Homepage: https://tuner.thums.com.br
Section: utils
Priority: optional
Depends: python3 (>= 3.9), python3-gi, gir1.2-ayatanaappindicator3-0.1, python3-pil, python3-six, libusb-1.0-0
Recommends: zenity
Description: $SUMMARY
 fttune serves the tune, live data and logs of the FuelTech ECU on this computer's USB cable to the page at
 https://tuner.thums.com.br, and runs in the background with an icon in the tray. Not made or approved by FuelTech.
EOF
printf '#!/bin/sh\nset -e\n%s\n' "$POSTINST" > "$WORK/deb/DEBIAN/postinst"
printf '#!/bin/sh\nset -e\n%s\n' "$PRERM" > "$WORK/deb/DEBIAN/prerm"
chmod 755 "$WORK/deb/DEBIAN/postinst" "$WORK/deb/DEBIAN/prerm"
dpkg-deb --root-owner-group -Zxz --build "$WORK/deb" "$OUT/fttuner-linux.deb" >/dev/null

# ---- rpm ----------------------------------------------------------------------------------------------------------
stage rpm
mkdir -p "$WORK/rpmbuild"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}
cat > "$WORK/rpmbuild/SPECS/fttuner.spec" <<EOF
Name: fttuner
Version: $VERSION
Release: 1
Summary: $SUMMARY
License: see https://github.com/thumsl/fttuner
URL: https://tuner.thums.com.br
BuildArch: noarch
AutoReqProv: no
Requires: python3 >= 3.9, python3-gobject, (libayatana-appindicator-gtk3 or typelib-1_0-AyatanaAppIndicator3-0_1)
Requires: (python3-pillow or python3-Pillow), python3-six, (libusb1 or libusb-1_0-0)
%global __os_install_post %{nil}
%define _build_id_links none

%description
fttune serves the tune, live data and logs of the FuelTech ECU on this computer's USB cable to the page at
https://tuner.thums.com.br, and runs in the background with an icon in the tray. Not made or approved by FuelTech.

%install
cp -a "$WORK/rpm/." %{buildroot}/

%files
/opt/fttuner
/usr/bin/fttuner
/usr/share/applications/fttuner.desktop
/usr/share/icons/hicolor/256x256/apps/fttuner.png
/usr/lib/udev/rules.d/70-fueltech.rules

%post
$POSTINST

%preun
if [ "\$1" -eq 0 ]; then              # removed, not upgraded (an upgrade's %post has run already)
$PRERM
fi
EOF
rpmbuild --quiet --define "_topdir $WORK/rpmbuild" -bb "$WORK/rpmbuild/SPECS/fttuner.spec"
cp "$WORK"/rpmbuild/RPMS/noarch/fttuner-*.rpm "$OUT/fttuner-linux.rpm"
echo "made $OUT/fttuner-linux.deb and $OUT/fttuner-linux.rpm (fttuner $VERSION)"
