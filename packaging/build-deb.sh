#!/usr/bin/env sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
BUILD=$(mktemp -d)
trap 'rm -rf "$BUILD"' EXIT
PACKAGE="$BUILD/wordstudy-wx"
DEST="$PACKAGE/usr/share/wordstudy-wx"
mkdir -p "$PACKAGE/DEBIAN" "$DEST" "$PACKAGE/usr/bin" "$PACKAGE/usr/share/applications" "$PACKAGE/usr/share/doc/wordstudy-wx" "$PACKAGE/usr/share/icons/hicolor/scalable/apps"
cp -R "$ROOT/wordstudy" "$DEST/"
find "$DEST" -name '__pycache__' -type d -prune -exec rm -rf {} +
cp "$ROOT/README.md" "$ROOT/LICENSE" "$DEST/"
cp "$ROOT/README.md" "$PACKAGE/usr/share/doc/wordstudy-wx/README.md"
cp "$ROOT/LICENSE" "$PACKAGE/usr/share/doc/wordstudy-wx/copyright"
cat > "$PACKAGE/DEBIAN/control" <<'CONTROL'
Package: wordstudy-wx
Version: 0.95~b2-1
Architecture: all
Maintainer: WordStudy contributors <noreply@example.invalid>
Section: education
Priority: optional
Conflicts: wordstudy-gtk
Replaces: wordstudy-gtk
Depends: python3 (>= 3.10), python3-wxgtk4.0 (>= 4.2), python3-certifi
Description: Native Linux Bible study with MySword and MyBible support
 Independent wxPython Bible study app with parallel translations,
 commentaries, dictionaries, study books, search, notes and bookmarks.
 Includes font, wrapping, Strong's, morphology and red-letter preferences.
 Supports common unencrypted MySword and MyBible SQLite modules.
CONTROL
cat > "$PACKAGE/usr/bin/wordstudy" <<'LAUNCH'
#!/bin/sh
cd /usr/share/wordstudy-wx
exec /usr/bin/python3 -m wordstudy "$@"
LAUNCH
chmod +x "$PACKAGE/usr/bin/wordstudy"
ln -s wordstudy "$PACKAGE/usr/bin/wordstudy-wx"
cp "$ROOT/packaging/org.wordstudy.WordStudyWX.svg" "$PACKAGE/usr/share/icons/hicolor/scalable/apps/"
sed 's|^Exec=.*|Exec=wordstudy|' "$ROOT/packaging/org.wordstudy.WordStudyWX.desktop" > "$PACKAGE/usr/share/applications/org.wordstudy.WordStudyWX.desktop"
dpkg-deb --build --root-owner-group "$PACKAGE" "$ROOT/../wordstudy-wx_0.95~b2-1_all.deb"
