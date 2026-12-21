"""Default WordStudy entry point: python -m wordstudy."""
from __future__ import annotations

import sys


def main() -> int:
    try:
        from .wx_app import main as start
    except ImportError as exc:
        if exc.name == "wx" or (exc.name or "").startswith("wx."):
            if sys.stderr is not None:
                print(
                    "wxPython is required. On Artix/Arch install python-wxpython "
                    "and wxwidgets-gtk3. On Debian/Ubuntu install python3-wxgtk4.0. "
                    "On Windows/macOS use: python -m pip install .",
                    file=sys.stderr,
                )
            return 2
        raise
    if "--check-imports" in sys.argv:
        # Also load the packaged CA bundle without requiring a network or display.
        from .module_downloader import create_download_ssl_context

        create_download_ssl_context()
        return 0
    return start()


if __name__ == "__main__":
    raise SystemExit(main())
