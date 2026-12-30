"""The Windows app: a native window, a taskbar button and a tray icon."""

import ctypes
import logging
import subprocess
import sys
import threading
import time
import winreg
from pathlib import Path

import pystray
import webview
from PIL import Image

from .db import Database
from .youtube import KEY_COOKIE, SignInError

log = logging.getLogger("metamusic")
APP_ID = "VirtualViking.MetaMusic"
ASSETS = Path(__file__).resolve().parent / "assets"
SM_SHUTTINGDOWN = 0x2000
SW_RESTORE = 9
YOUTUBE = "https://music.youtube.com/"
SIGN_IN = ("https://accounts.google.com/ServiceLogin?service=youtube"
           "&continue=https%3A%2F%2Fmusic.youtube.com%2F")
DWMWA_DARK_MODE, DWMWA_CAPTION_COLOUR = 20, 35
CAPTIONS = {  # title bar colours that continue the top edge of each theme
    "cover": 0x14161B, "black": 0x050506, "graphite": 0x1B1C1F, "silver": 0x3A3C41,
    "blue": 0x0C1626, "brown": 0x1C130E, "white": 0xE6E8EE,
}


RUN_KEY, RUN_NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "MetaMusic"


def starts_with_windows() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, RUN_NAME)[0] == _start_command()
    except OSError:
        return False


def start_with_windows(enabled: bool) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, _start_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


def _start_command() -> str:
    return f'"{sys.executable}" --hidden'


class Shell:
    # Only the packaged app can be started by Windows on its own.
    can_autostart = bool(getattr(sys, "frozen", False))
    autostart = property(lambda self: starts_with_windows())

    def set_autostart(self, enabled: bool) -> None:
        start_with_windows(enabled)

    def reveal(self, path: Path) -> None:
        """Show a file in Windows Explorer."""
        subprocess.Popen(f'explorer.exe /select,"{path}"')

    def __init__(self, db: Database):
        self._db = db
        self._window: webview.Window | None = None
        self._tray: pystray.Icon | None = None
        self._quitting = False
        self._full = False
        self._sign_in: webview.Window | None = None
        self._sign_in_lock = threading.Lock()

    def run(self, url: str, storage: Path, hidden: bool = False) -> None:
        """Show the window. Returns when the user quits. Must run on the main thread."""
        # Gives the app its own taskbar button and icon.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        self._window = webview.create_window(
            "Meta Music", url, width=1320, height=860, min_size=(420, 560),
            background_color="#14161B", hidden=hidden)
        self._window.events.closing += self._on_closing
        self._window.events.before_show += lambda: self._style_title_bar(self._window)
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

    def _style_title_bar(self, window: webview.Window) -> None:
        try:
            theme = self._db.settings()["theme"]
            colour = CAPTIONS.get(theme, CAPTIONS["cover"])
            # Windows wants the colour as blue, green, red.
            colour = (colour & 0xFF) << 16 | colour & 0xFF00 | colour >> 16
            for attribute, value in ((DWMWA_DARK_MODE, theme != "white"), (DWMWA_CAPTION_COLOUR, colour)):
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    window.native.Handle.ToInt32(), attribute, ctypes.byref(ctypes.c_int(value)), 4)
        except Exception:
            log.exception("Could not style the title bar")

    def set_theme(self, _theme: str) -> None:
        self._style_title_bar(self._window)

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

    def youtube_cookie(self, interactive: bool) -> str | None:
        """Read the YouTube Music session from a Google sign-in window.

        Without interactive, a hidden window reuses the last sign-in. None means that the
        window was closed or no session was found.
        """
        with self._sign_in_lock:
            closed = threading.Event()
            window = webview.create_window(
                "Connect YouTube Music", SIGN_IN if interactive else YOUTUBE, width=560, height=780,
                background_color="#FFFFFF", hidden=not interactive)
            window.events.closed += closed.set
            window.events.before_show += lambda: self._style_title_bar(window)
            self._sign_in = window
            deadline = time.monotonic() + (900 if interactive else 25)
            try:
                while not closed.wait(1) and time.monotonic() < deadline:
                    url = window.get_current_url() or ""
                    if "accounts.google.com" in url and "/rejected" in url:
                        raise SignInError(
                            "Google does not allow signing in from this window. Use your browser instead, below.")
                    if not url.startswith(YOUTUBE):
                        continue
                    pairs = {m.key: m.value for c in window.get_cookies() or [] for m in c.values()}
                    if KEY_COOKIE in pairs:
                        return "; ".join(f"{k}={v}" for k, v in pairs.items())
                return None
            finally:
                self._sign_in = None
                if not closed.is_set():
                    window.destroy()

    def clear_cookies(self) -> None:
        self._window.clear_cookies()

    def quit(self) -> None:
        self._quitting = True
        if self._sign_in:
            self._sign_in.destroy()
        self._window.destroy()
