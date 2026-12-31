#!/usr/bin/env bash
# Build a macOS .app for Apple Silicon (also works on Intel).
#
#   chmod +x build-macos.sh
#   ./build-macos.sh
#
# Requires: macOS 12+, Xcode command line tools (for tkinter/system libs is not
# needed), Python 3.9+ from python.org or Homebrew. PyInstaller cannot cross
# compile, so this must run on a Mac.
set -euo pipefail
cd "$(dirname "$0")"

VERSION="$(python3 - <<'PY'
import re
print(re.search(r'__version__\s*=\s*"([^"]+)"', open("version.py").read()).group(1))
PY
)"
NAME="CLReview-v$VERSION"
ARCH="$(uname -m)"
echo "building $NAME for macOS/$ARCH"

if [ "$ARCH" != "arm64" ]; then
  echo "WARNING: this Mac is $ARCH; the app will be $ARCH, not Apple Silicon." >&2
fi

if [ ! -d .venv ]; then
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

python -m pip install --quiet --upgrade pip
# pillow-jxl-plugin is optional (only the hidden cache preview path uses it);
# fall back to plain Pillow when no wheel exists for this architecture.
python -m pip install --quiet -r requirements.txt pyinstaller \
  || python -m pip install --quiet Pillow pillow-heif rawpy pyinstaller

pyinstaller --noconfirm --clean --windowed \
  --name "$NAME" \
  --icon "asset/icon.icns" \
  --collect-all pillow_jxl --collect-all pillow_heif --collect-all rawpy --collect-all watchfiles \
  --collect-all watchfiles \
  --add-data "static:static" \
  --add-data "asset:asset" \
  app.py

# ditto keeps the bundle signature/attributes intact when zipped.
ditto -c -k --sequesterRsrc --keepParent "dist/$NAME.app" "dist/$NAME-macos-$ARCH.zip"

echo
echo "app:  dist/$NAME.app"
echo "zip:  dist/$NAME-macos-$ARCH.zip"
echo "run:  open \"dist/$NAME.app\""
