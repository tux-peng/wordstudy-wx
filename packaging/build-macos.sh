#!/usr/bin/env bash
# Build a standalone macOS .app using native Python and PyInstaller.
set -euo pipefail

if [[ "$(uname -s)" != Darwin ]]; then
    echo "Build on macOS; PyInstaller cannot cross-compile a Mac app from Linux or Windows." >&2
    exit 1
fi

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-python3}"
BUILD="$ROOT/build/macos"
VENV="$BUILD/venv"
DIST="$ROOT/dist/macos"
APP="$DIST/WordStudy.app"

if ! "$PYTHON" -c 'import sys, platform; assert sys.platform == "darwin" and sys.version_info >= (3, 10); assert platform.machine() in ("arm64", "x86_64")'; then
    echo "Use a native macOS Python 3.10+ with wxPython wheels (Python 3.12 recommended)." >&2
    exit 1
fi

mkdir -p "$BUILD" "$DIST"
"$PYTHON" -m venv "$VENV"
PY="$VENV/bin/python"
"$PY" -m pip install --upgrade pip
# Require a wxPython wheel rather than attempting a lengthy source build.
"$PY" -m pip install --only-binary=wxPython . 'pyinstaller>=6,<7' 'Pillow>=10'
"$PY" "$ROOT/packaging/build-icons.py" "$BUILD/icons"
"$PY" -c 'import wx, wx.stc, wx.html; print("wxPython", wx.version())'
"$PY" -m unittest discover -s tests -v

ARCH="$("$PY" -c 'import platform; print(platform.machine())')"
VERSION="$("$PY" -c 'from importlib.metadata import version; print(version("wordstudy-wx"))')"
ZIP="$DIST/WordStudy-macOS-$ARCH.zip"

# PyInstaller bundles the interpreter, wxPython and native libraries.
# Use the interpreter architecture so both Intel and Apple Silicon builds work.
"$PY" -m PyInstaller \
    --noconfirm --clean --onedir --windowed \
    --name WordStudy \
    --icon "$BUILD/icons/WordStudy.icns" \
    --osx-bundle-identifier org.wordstudy.WordStudy \
    --target-architecture "$ARCH" \
    --paths "$ROOT" \
    --hidden-import wx.stc \
    --hidden-import wx.html \
    --exclude-module gi \
    --collect-data certifi \
    --copy-metadata certifi \
    --add-data "$ROOT/LICENSE:." \
    --workpath "$BUILD/pyinstaller" \
    --specpath "$BUILD" \
    --distpath "$DIST" \
    "$ROOT/packaging/macos_entry.py"

[[ -x "$APP/Contents/MacOS/WordStudy" ]] || {
    echo "Missing application executable." >&2
    exit 1
}

# Set version metadata before signing. PyInstaller signs native components
# during the build; re-sign the outer bundle after modifying Info.plist.
"$PY" - "$APP/Contents/Info.plist" "$VERSION" <<'PYCODE'
import plistlib
import sys
from pathlib import Path
from packaging.version import Version

path = Path(sys.argv[1])
with path.open("rb") as stream:
    info = plistlib.load(stream)
icon_name = info.get("CFBundleIconFile", "")
if not icon_name:
    raise SystemExit("Missing CFBundleIconFile")
icon_path = path.parent / "Resources" / icon_name
if not icon_path.is_file() and not icon_path.with_suffix(".icns").is_file():
    raise SystemExit(f"Missing bundled icon: {icon_path}")
# Apple's bundle version fields use numeric components, not PEP 440 suffixes.
version = Version(sys.argv[2])
info["CFBundleShortVersionString"] = f"{version.major}.{version.minor}.{version.micro}"
info["CFBundleVersion"] = (
    f"{version.major}.{version.minor}.{version.pre[1]}" if version.pre
    else info["CFBundleShortVersionString"]
)
info["WordStudyVersion"] = str(version)
with path.open("wb") as stream:
    plistlib.dump(info, stream)
PYCODE
codesign --force --sign - "$APP"
codesign --verify --deep --strict "$APP"

# Verify frozen imports and CA bundle without opening a window or touching user data.
"$APP/Contents/MacOS/WordStudy" --check-imports

# ditto preserves bundle symlinks and executable permissions in the ZIP.
rm -f "$ZIP"
ditto -c -k --sequesterRsrc --keepParent "$APP" "$ZIP"
printf '\nApp bundle: %s\nZIP archive: %s\n' "$APP" "$ZIP"
printf 'Launch locally: open "%s"\n' "$APP"
printf 'Ad-hoc signed only; not Developer ID signed or notarized.\n'
