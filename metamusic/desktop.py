"""The Windows app: a native window, a taskbar button and a tray icon."""

import ctypes
import logging
import threading
from pathlib import Path

import pystray
import webview
from PIL import Image

from .db import Database

log = logging.getLogger("metamusic")
APP_ID = "VirtualViking.MetaMusic"
ASSETS = Path(__file__).resolve().parent / "assets"
SM_SHUTTINGDOWN = 0x2000
SW_RESTORE = 9
DWMWA_DARK_MODE, DWMWA_CAPTION_COLOUR = 20, 35


class Shell:
    def __init__(self, db: Database):
        self._db = db
        self._window: webview.Window | None = None
        self._tray: pystray.Icon | None = None
        self._quitting = False
        self._full = False

    def run(self, url: str, storage: Path, hidden: bool = False) -> None:
        """Show the window. Returns when the user quits. Must run on the main thread."""
        # Gives the app its own taskbar button and icon.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        self._window = webview.create_window(
            "Meta Music", url, width=1320, height=860, min_size=(900, 620),
            background_color="#14161B", hidden=hidden)
        self._window.events.closing += self._on_closing
        self._window.events.before_show += self._style_title_bar
        self._tray = pystray.Icon(
            "MetaMusic", Image.open(ASSETS / "icon.png"), "Meta Music", pystray.Menu(
                pystray.MenuItem("Open Meta Music", lambda: self.show(), default=True),
                pystray.MenuItem("Watch inbox", self._toggle_watching,
                                 checked=lambda _: not self._db.settings()["paused"]),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit", lambda: self.quit())))
        self._tray.run_detached()
        try:
            webview.start(storage_path=str(storage), private_mode=False,
                          icon=str(ASSETS / "icon.ico"))
        finally:
            self._tray.stop()

    def _handle(self) -> int:
        return self._window.native.Handle.ToInt32()

    def _style_title_bar(self) -> None:
        try:
            for attribute, value in ((DWMWA_DARK_MODE, 1), (DWMWA_CAPTION_COLOUR, 0x1B1614)):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    self._handle(), attribute, ctypes.byref(ctypes.c_int(value)), 4)
        except Exception:
            log.exception("Could not style the title bar")

    def _on_closing(self) -> bool:
        # Cancelling the close while Windows shuts down would block the shutdown.
        if self._quitting or ctypes.windll.user32.GetSystemMetrics(SM_SHUTTINGDOWN):
            return True
        # Hiding has to wait until this handler has returned to the window thread.
        threading.Thread(target=self._hide, daemon=True).start()
        return False

    def _hide(self) -> None:
        self._window.hide()
        if not self._db.settings().get("tray_hint_shown"):
            self._db.save_settings({"tray_hint_shown": True})
            self._tray.notify("Music and the inbox keep running. Use this icon to reopen or quit.",
                              "Meta Music is still running")

    def _toggle_watching(self) -> None:
        self._db.save_settings({"paused": not self._db.settings()["paused"]})

    def show(self) -> None:
        self._window.show()
        user32 = ctypes.windll.user32
        if user32.IsIconic(self._handle()):
            user32.ShowWindow(self._handle(), SW_RESTORE)
        user32.SetForegroundWindow(self._handle())

    def folder(self) -> str | None:
        """Ask for a folder with the normal Windows picker."""
        chosen = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return chosen[0] if chosen else None

    def fullscreen(self) -> bool:
        self._window.toggle_fullscreen()
        self._full = not self._full
        return self._full

    def quit(self) -> None:
        self._quitting = True
        self._window.destroy()
