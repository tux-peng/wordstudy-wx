# WordStudy

Cross-platform Bible study application using wxPython. Reads unencrypted MySword (.mybible) and MyBible (.SQLite3) modules.

## Features

- Bible reading with cascading book, chapter and verse selectors, parallel translations, and optional verse-aligned scrolling
- Commentary, dictionaries, clickable Strong's numbers and morphology tags, study books, maps, search, notes and bookmarks
- Inline module-local images, map viewer with fit/100%/zoom, and resizable reading panes
- Text zoom, separate Bible/study/notes/title fonts, Default/Solarized Light/Solarized Dark palettes and custom reader colours
- Local module import (.mybible, .SQLite3, .zip, .gz), uninstallation and optional online downloads

## Install

On Artix/Arch:

```sh
sudo pacman -S python python-wxpython wxwidgets-gtk3 python-certifi python-pipx
git clone https://github.com/tux-peng/wordstudy-wx.git
cd wordstudy-wx
bash install.sh pipx
```

Use bash install.sh pip for a private pip virtual environment. Both methods use system site packages to access the distribution's wxPython. The installer adds a desktop launcher unless --no-desktop is supplied as the second argument.

On Debian/Ubuntu, install python3-wxgtk4.0 (4.2 or newer), python3-certifi, python3-venv and pipx. On Fedora, install python3-wxpython4, python3-certifi and pipx. On Windows/macOS, use a supported Python with available wxPython wheels and run python -m pip install . from the checkout.

Launch with **wordstudy**, or from the checkout:

```sh
python -m wordstudy
```

On Linux, ./run.sh uses /usr/bin/python3. wxPython is the required GUI toolkit. The wordstudy-wx command and python -m wordstudy.wx_main also launch the application. No PyGObject bindings are required; Linux wxPython may use wxGTK internally.

The Debian package can be built with sh packaging/build-deb.sh. The Python distribution and Debian package are named wordstudy-wx, and the desktop icon identifier is org.wordstudy.WordStudyWX. If upgrading from the old pipx package, close WordStudy and run pipx uninstall wordstudy-gtk before installing the renamed package. For an old pip installation, uninstall the old package using its original Python environment. Remove any obsolete desktop launcher or manually created wrapper from the old installation if necessary.

## Reading and preferences

The central pane has Bible and Books / Maps tabs. The Bible dropdowns list only references present in the selected translation. Selecting a verse jumps to it and updates notes and commentary. On reopening WordStudy, the last Bible translation and reading passage are restored; if you scrolled after selecting a verse, the first visible verse is saved instead. Books / Maps returns to the last selected module and topic, dictionaries reopen the last lookup, and the selected commentary follows the restored Bible passage. Study pane scrolling and the active Bible/Books tab and Commentary/Dictionary/Notes tab are also remembered. The parallel reader stays hidden until enabled. Zoom − / Zoom + adjust Bible, parallel, commentary, dictionary, book and note text by one point for the current session without changing saved font sizes.

Books / Maps uses its own table of contents and article reader with inline images. Commentary, Dictionary, Notes and Search are in the right-hand study notebook. Click a Strong's number or morphology tag in the Bible reader to look it up in the selected dictionary. Either tag type can be hidden independently in Preferences. Full rich-text hyperlink activation beyond these Bible tags is not yet implemented.

## Modules

Open **Preferences → Add/Remove Modules**. The manager has Installed Modules (including local Import and Uninstall), MyBible (Recommended), and MySword tabs.

On first opening the manager, choose Go online or Stay offline. The choice is remembered and can be changed with Enable online module downloads in Preferences. Offline mode makes no catalog or download requests. Online mode automatically loads the MyBible registry; MySword only browses after you select a language and type and press Browse selected. Opening the manager applies any pending online checkbox change immediately; cancelling Preferences does not undo module operations or the online choice.

Check each third-party module's license before use. Uninstalling a module retains personal notes, bookmarks and preferences.

User data is stored in ~/.local/share/wordstudy-wx/ on Linux and macOS (or under XDG_DATA_HOME), and %LOCALAPPDATA%\WordStudyWX on Windows. On first launch, if the new directory does not exist, WordStudy renames the old wordstudy-gtk or WordStudyGTK directory to the new name, preserving modules, notes, bookmarks and preferences. Close the old application before upgrading. If both directories already exist, the new directory is used and the old one is left untouched; no automatic merge is attempted.

## Windows portable build (PyInstaller)

The Windows bundle uses native Windows Python, wxPython and PyInstaller, without MSYS2 or GObject introspection. In [GitHub Actions](https://github.com/tux-peng/wordstudy-wx/actions), run Windows PyInstaller bundle and download WordStudy-Windows-x64 after a successful build.

Extract the entire ZIP and launch WordStudy.exe. Keep the _internal folder beside the executable. The portable build is unsigned.

For a local build on Windows, install native 64-bit Python 3.12. From PowerShell in the checkout, run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging/build-windows.ps1
```

The script creates a private build environment, installs the dependencies, generates the executable's icon from the existing SVG, runs the tests, builds and checks the frozen executable, and creates dist/WordStudy-Windows-x64.zip. The unpacked bundle is in dist/WordStudy/. The old bash packaging/build-windows.sh command remains a wrapper for Git Bash. The Windows workflow uses the same PowerShell script; the display-backed GUI smoke test runs on Linux.

## macOS app bundle (PyInstaller)

Build on a Mac using Python 3.12 (recommended), with a wxPython wheel available
for your Python version and architecture. From the checkout:

```sh
PYTHON=python3.12 bash packaging/build-macos.sh
```

The script creates a private build environment, installs wxPython and
PyInstaller, generates a Retina ICNS icon from packaging/org.wordstudy.WordStudyWX.svg, runs the unit tests, builds a standalone Finder-launchable app,
checks the frozen imports, and creates a ZIP:

- dist/macos/WordStudy.app
- dist/macos/WordStudy-macOS-arm64.zip (Apple Silicon) or
  dist/macos/WordStudy-macOS-x86_64.zip (Intel)

To also create a compressed DMG with a drag-to-Applications shortcut and the
Blue Oak Model License attached as a software license agreement, pass `dmg`:

```sh
PYTHON=python3.12 bash packaging/build-macos.sh dmg
```

This retains the app and ZIP and creates
`dist/macos/WordStudy-macOS-arm64.dmg` or
`dist/macos/WordStudy-macOS-x86_64.dmg`. The build verifies the embedded
license resources and the disk image. The license helper is adapted from
Jared Hobbs's MIT-licensed DMG license script; it uses `hdiutil udifrez`
instead of the older Rez/flatten commands. Apple has deprecated this license
mechanism, so the mount-time agreement may not appear on every macOS version.
A `LICENSE.txt` copy is also included inside the DMG.

Open the app with open dist/macos/WordStudy.app, or copy it to Applications.
The recipient does not need Python or wxPython installed. Build separately
with the appropriate native Python for each architecture; this is not a
universal binary or a cross-compiler.

The app is ad-hoc signed, not Developer ID signed or notarized. Gatekeeper
may block downloaded copies; public distribution requires separate signing
and notarization. The macOS data path is
~/.local/share/wordstudy-wx/ (or under XDG_DATA_HOME), outside the app bundle.

The macOS app bundle workflow can also be run from GitHub Actions. It builds
separate Intel and Apple Silicon ZIP archives and licensed DMGs on native
runners and uploads them after checking the frozen executable and disk image. Both macOS and Windows use the same SVG
artwork, converted at build time; Pillow is only a build dependency.

Both portable builds include Certifi's CA certificate bundle. The module
downloaders use it alongside the system trust store for verified HTTPS
connections, including hostname checks. No separate Python or certificate
installation is needed for the bundled apps. The frozen executable's
`--check-imports` check also verifies that the CA file can be loaded.
Rebuild with an updated Certifi dependency to refresh the bundled roots.

## Tests

Headless tests require Certifi (install it in your test environment):

```sh
python -m pip install certifi
python -m unittest discover -s tests -v
```

With wxPython and a display (use an isolated data directory for the GUI test):

```sh
XDG_DATA_HOME="$(mktemp -d)" python -m wordstudy --check-runtime
```

## License

[Blue Oak Model License 1.0.0](LICENSE). wxPython/wxWidgets use the [wxWindows Library Licence](https://www.wxpython.org/pages/license/); they and other dependencies retain their own licenses and notices. Third-party Bible and study modules have their own licenses.
