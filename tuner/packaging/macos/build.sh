#!/bin/bash
# Build fttuner.app, its .dmg and the .zip the app's updater takes, on a Mac with Apple silicon. From anywhere,
# with python3 on PATH holding pyinstaller, pystray and Pillow:
#
#   tuner/packaging/macos/build.sh        -> dist/fttuner-macos-arm64.dmg, dist/fttuner-macos-arm64.zip
#
# libusb is built here from its release's source, for macOS 11 on, unless FTTUNER_LIBUSB names a libusb-1.0.dylib.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../../.." && pwd)
cd "$ROOT"
LIBUSB_VERSION=1.0.30
LIBUSB_SHA256=fea36f34f9156400209595e300840767ab1a385ede1dc7ee893015aea9c6dbaf
export MACOSX_DEPLOYMENT_TARGET=11.0

if [ -z "${FTTUNER_LIBUSB:-}" ]; then
  work=$(mktemp -d)
  curl -fsSL -o "$work/libusb.tar.bz2" \
    "https://github.com/libusb/libusb/releases/download/v$LIBUSB_VERSION/libusb-$LIBUSB_VERSION.tar.bz2"
  echo "$LIBUSB_SHA256  $work/libusb.tar.bz2" | shasum -a 256 -c -
  tar -xjf "$work/libusb.tar.bz2" -C "$work"
  (cd "$work/libusb-$LIBUSB_VERSION" && ./configure --disable-static --quiet && make -j"$(sysctl -n hw.ncpu)" >/dev/null)
  cp "$work/libusb-$LIBUSB_VERSION/libusb/.libs/libusb-1.0.0.dylib" "$work/libusb-1.0.dylib"
  install_name_tool -id @rpath/libusb-1.0.dylib "$work/libusb-1.0.dylib"
  export FTTUNER_LIBUSB="$work/libusb-1.0.dylib"
fi

rm -rf build/fttuner dist/fttuner dist/fttuner.app dist/fttuner-macos-arm64.zip dist/fttuner-macos-arm64.dmg
python3 -m PyInstaller --noconfirm --distpath dist --workpath build tuner/packaging/fttuner.spec
codesign --force --deep --sign - dist/fttuner.app       # signed ad hoc: Apple silicon runs nothing unsigned
ditto -c -k --keepParent dist/fttuner.app dist/fttuner-macos-arm64.zip
stage=$(mktemp -d)
cp -R dist/fttuner.app "$stage/"
ln -s /Applications "$stage/Applications"
hdiutil create -volname fttuner -srcfolder "$stage" -ov -format UDZO dist/fttuner-macos-arm64.dmg
echo "made dist/fttuner-macos-arm64.dmg and dist/fttuner-macos-arm64.zip"
