"""The app window: the web interface in scpm/web, shown with pywebview.

pywebview uses the Edge WebView2 engine that ships with Windows 10 and 11.
If pywebview is not installed (or cannot start), run() returns False and the
caller falls back to the classic Tkinter window.
"""
from __future__ import annotations

import sys
from pathlib import Path

from .config import APP_NAME


def web_dir() -> Path:
    here = Path(__file__).parent / "web"
    if here.exists():
        return here
    return Path(getattr(sys, "_MEIPASS", "")) / "scpm" / "web"      # PyInstaller one-file build


def _find_hwnd(title: str) -> int | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        return ctypes.windll.user32.FindWindowW(None, title) or None
    except Exception:
        return None


def run(debug: bool = False) -> bool:
    try:
        import webview
    except ImportError:
        return False
    from .webapi import Api

    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    api = Api()
    window = webview.create_window(APP_NAME, str(web_dir() / "index.html"), js_api=api,
                                   width=1320, height=860, min_size=(1000, 640), background_color="#0f1420")
    api._set_window(window)

    def on_shown():
        # live input works without a window handle, but with one it keeps working in the background
        api._live.hwnd = _find_hwnd(APP_NAME)

    def on_closing():
        return api._confirm_close()

    window.events.shown += on_shown
    window.events.closing += on_closing
    try:
        webview.start(debug=debug)
    except Exception as e:  # noqa: BLE001
        print(f"Could not start the web window ({e}); using the classic window.", file=sys.stderr)
        api._close()
        return False
    api._close()
    return True
