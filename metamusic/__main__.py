"""Start Meta Music. Use --no-window [--port N] to run only the service while developing."""

import argparse
import json
import logging
import msvcrt
import socket
import threading
import urllib.request
from logging.handlers import RotatingFileHandler
from pathlib import Path

import uvicorn

from .api import create_app
from .catalog import Catalog
from .db import Database, data_dir

PREFERRED_PORT = 47365


def claim_instance(folder: Path):
    """Hold a lock for as long as the app runs. None means another copy has it."""
    handle = open(folder / "instance.lock", "a+")
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def show_running_copy(folder: Path) -> None:
    try:
        port = json.loads((folder / "instance.json").read_text())["port"]
        request = urllib.request.Request(f"http://127.0.0.1:{port}/api/window/show", method="POST")
        urllib.request.urlopen(request, timeout=5).close()
    except (OSError, ValueError, KeyError):
        pass  # it is still starting up or shutting down


def open_socket(port: int | None) -> socket.socket:
    """Use the preferred port, or any free one if another program has it."""
    for candidate in ([port] if port else [PREFERRED_PORT, 0]):
        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", candidate))
            return sock
        except OSError:
            sock.close()
    raise SystemExit(f"Port {port} is already in use")


def main() -> None:
    parser = argparse.ArgumentParser(prog="metamusic")
    parser.add_argument("--no-window", action="store_true")
    parser.add_argument("--hidden", action="store_true", help="start in the tray")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()

    folder = data_dir()
    lock = claim_instance(folder)
    if lock is None:
        show_running_copy(folder)
        return

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[RotatingFileHandler(
            folder / "metamusic.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")])
    logging.getLogger("httpx").setLevel(logging.WARNING)

    sock = open_socket(args.port)
    port = sock.getsockname()[1]
    (folder / "instance.json").write_text(json.dumps({"port": port}))
    db = Database(folder / "metamusic.db")
    shell = None
    if not args.no_window:
        from .desktop import Shell
        shell = Shell(db)

    app = create_app(db, Catalog(), shell)
    # log_config=None: a windowed program has no console to write to.
    server = uvicorn.Server(uvicorn.Config(
        app, log_config=None, access_log=False, timeout_graceful_shutdown=2))
    try:
        if shell is None:
            print(f"Meta Music is running at http://127.0.0.1:{port}")
            server.run(sockets=[sock])
            return
        # The socket is already listening after this, so the window never loads too early.
        sock.listen(128)
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, name="server")
        thread.start()
        try:
            shell.run(f"http://127.0.0.1:{port}", folder / "webview", args.hidden)
        finally:
            server.should_exit = True
            thread.join(timeout=15)
    except Exception:
        logging.getLogger("metamusic").exception("Meta Music stopped unexpectedly")
        raise
    finally:
        db.close()
        lock.close()


if __name__ == "__main__":
    main()
