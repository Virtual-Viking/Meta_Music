"""Share the library on the home network: a phone page, and WebDAV for file managers.

This is a separate server from the app's own interface, which stays reachable from this PC only.
It is off until the user turns it on, and everything needs the access code.
"""

import base64
import hashlib
import hmac
import ipaddress
import logging
import mimetypes
import os
import secrets
import socket
import threading
import time
import uuid
import zipfile
from email.utils import formatdate
from pathlib import Path
from urllib.parse import quote, unquote
from xml.sax.saxutils import escape

import segno
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from . import tags
from .db import Database
from .exporter import TEMP_PREFIX, safe_name
from .library import Library

log = logging.getLogger("metamusic")
PORT = 47366
COOKIE = "metamusic"
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # nothing that looks alike
PAGE = Path(__file__).resolve().parent / "assets" / "share.html"
UPLOADS = "From phone"
MAX_UPLOAD = 4 * 1024 ** 3
CHUNK = 1024 * 1024


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(10))


def addresses() -> list[str]:
    """This PC's home network addresses, the most likely one first."""
    found = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # sends nothing; only picks the network in use
            found.append(probe.getsockname()[0])
        except OSError:
            pass
    try:
        found += [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    return [a for a in dict.fromkeys(found) if _is_home(a) and not a.startswith("127.")]


def _is_home(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    address = getattr(address, "ipv4_mapped", None) or address
    return address.is_private or address.is_loopback


class _Sink:
    """Collects what zipfile writes so that it can be sent while the archive is being made."""

    def __init__(self):
        self.parts: list[bytes] = []

    def write(self, data) -> int:
        self.parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data, self.parts = b"".join(self.parts), []
        return data


def _zip(files: list[tuple[Path, str]]):
    sink = _Sink()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED) as archive:
        for path, name in files:
            try:
                source = open(path, "rb")
            except OSError:
                continue
            with source, archive.open(zipfile.ZipInfo(name), "w", force_zip64=True) as entry:
                while chunk := source.read(CHUNK):
                    entry.write(chunk)
                    yield sink.take()
    yield sink.take()


async def _receive(request: Request, target: Path) -> Path:
    """Save an upload under a hidden name first, so the inbox never sees half a file."""
    temp = target.parent / f".upload-{uuid.uuid4().hex}"
    size = 0
    try:
        await run_in_threadpool(target.parent.mkdir, parents=True, exist_ok=True)
        with open(temp, "wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, "This file is too large")
                await run_in_threadpool(out.write, chunk)
        final, n = target, 2
        while final.exists() and final.stat().st_size:
            final = target.with_name(f"{target.stem} ({n}){target.suffix}")
            n += 1
        os.replace(temp, final)
        return final
    except OSError as exc:
        log.warning("Upload failed: %s", exc)
        raise HTTPException(507, "The PC could not save this file") from exc
    finally:
        temp.unlink(missing_ok=True)


def create_share_app(db: Database, library: Library) -> FastAPI:
    app = FastAPI(title="Meta Music sharing", docs_url=None, redoc_url=None, openapi_url=None)

    def token() -> str:
        return hashlib.sha256(f"metamusic:{db.settings()['share_code']}".encode()).hexdigest()

    def is_code(value: str) -> bool:
        code = db.settings()["share_code"]
        return bool(code) and hmac.compare_digest(value.strip().lower().encode(), code.encode())

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not request.client or not _is_home(request.client.host):
            return Response("Only available on the home network", 403)
        path = request.url.path
        if path == "/dav" or path.startswith("/dav/"):
            kind, _, value = request.headers.get("authorization", "").partition(" ")
            try:
                password = base64.b64decode(value).decode().partition(":")[2] if kind.lower() == "basic" else ""
            except ValueError:
                password = ""
            if not is_code(password):
                return Response("Access code needed", 401, {"WWW-Authenticate": 'Basic realm="Meta Music"'})
        elif path != "/" and not hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), token().encode()):
            return Response("Access code needed", 401)
        response = await call_next(request)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/")
    def page(request: Request, code: str | None = None):
        if code is not None and is_code(code):
            # Redirect so that the code does not stay in the address bar.
            answer = RedirectResponse("/", 303)
            answer.set_cookie(COOKIE, token(), max_age=90 * 86400, httponly=True, samesite="lax")
            return answer
        signed_in = hmac.compare_digest(request.cookies.get(COOKIE, "").encode(), token().encode())
        html = PAGE.read_text(encoding="utf-8").replace(
            "{{state}}", "in" if signed_in else "wrong" if code is not None else "out")
        return HTMLResponse(html, headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                       "frame-ancestors 'none'; form-action 'self'"})

    @app.get("/tracks")
    def tracks():
        return library.tracks()

    @app.get("/cover/{track_id}")
    def cover(track_id: int):
        path = library.cover(track_id, 600)
        if not path:
            raise HTTPException(404, "No artwork")
        return FileResponse(path, headers={"Cache-Control": "private, max-age=604800"})

    @app.get("/play/{track_id}")
    def play(track_id: int):
        found = library.audio(track_id)
        if not found:
            raise HTTPException(404, "This track could not be opened")
        return FileResponse(found[0], media_type=found[1])

    @app.get("/download/{track_id}")
    def download(track_id: int):
        path = library.path(track_id)
        if not path:
            raise HTTPException(404, "This track could not be opened")
        return FileResponse(path, filename=path.name)

    @app.get("/zip")
    def download_all(ids: str, name: str = "Music"):
        files, used = [], set()
        for id_ in ids.split(",")[:500]:
            path = library.path(int(id_)) if id_.isdigit() else None
            if path:
                entry, n = path.name, 2
                while entry.lower() in used:
                    entry, n = f"{path.stem} ({n}){path.suffix}", n + 1
                used.add(entry.lower())
                files.append((path, entry))
        if not files:
            raise HTTPException(404, "Nothing to download")
        return StreamingResponse(_zip(files), media_type="application/zip", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(safe_name(name) or 'Music')}.zip"})

    def inbox() -> Path:
        value = db.settings()["inbox"]
        if not value or not Path(value).is_dir():
            raise HTTPException(409, "The inbox folder on the PC is not available")
        return Path(value)

    def check_audio(name: str) -> None:
        if Path(name).suffix.lower() not in tags.EXTENSIONS:
            raise HTTPException(415, "This is not a supported music file")

    @app.put("/upload")
    async def upload(request: Request, name: str):
        name = safe_name(name.replace("\\", "/").rsplit("/", 1)[-1])
        check_audio(name)
        saved = await _receive(request, inbox() / UPLOADS / name)
        return {"name": saved.name}

    # WebDAV: the library is read-only, and music can be added to the inbox.

    def locate(path: str) -> tuple[Path | None, bool]:
        """The file behind a WebDAV path, and whether it is in the inbox. None is the top level."""
        parts = [p for p in unquote(path).replace("\\", "/").split("/") if p]
        if not parts:
            return None, False
        settings = db.settings()
        root = {"Library": settings["export"], "Inbox": settings["inbox"]}.get(parts[0])
        if not root or any(p.startswith(".") or ":" in p for p in parts[1:]):
            raise HTTPException(404, "Not found")
        target = Path(root, *parts[1:]).resolve()
        if not target.is_relative_to(Path(root).resolve()):
            raise HTTPException(404, "Not found")
        return target, parts[0] == "Inbox"

    def entry(href: str, name: str, path: Path | None) -> str:
        folder, extra = path is None or path.is_dir(), ""
        if path is not None:
            stat = path.stat()
            extra = f"<D:getlastmodified>{formatdate(stat.st_mtime, usegmt=True)}</D:getlastmodified>"
            if not folder:
                kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                extra += (f"<D:getcontentlength>{stat.st_size}</D:getcontentlength>"
                          f"<D:getcontenttype>{kind}</D:getcontenttype>"
                          f'<D:getetag>"{stat.st_mtime_ns:x}-{stat.st_size:x}"</D:getetag>')
        return (f"<D:response><D:href>{escape(quote(href))}</D:href><D:propstat><D:prop>"
                f"<D:displayname>{escape(name)}</D:displayname>"
                f"<D:resourcetype>{'<D:collection/>' if folder else ''}</D:resourcetype>{extra}"
                f"</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")

    def listing(path: str, depth: str) -> Response:
        target, _ = locate(path)
        base = "/dav/" + "/".join(p for p in unquote(path).split("/") if p)
        if target is not None and not target.exists():
            raise HTTPException(404, "Not found")
        folder = target is None or target.is_dir()
        base = base.rstrip("/") + ("/" if folder else "")
        items = [entry(base, base.rstrip("/").rsplit("/", 1)[-1], target)]
        if folder and depth != "0":
            if target is None:
                settings = db.settings()
                children = [(n, Path(p)) for n, p in (("Library", settings["export"]), ("Inbox", settings["inbox"]))
                            if p and Path(p).is_dir()]
            else:
                children = [(c.name, c) for c in sorted(target.iterdir(), key=lambda c: c.name.casefold())
                            if not c.name.startswith((".", TEMP_PREFIX))]
            for name, child in children:
                try:
                    items.append(entry(f"{base}{name}{'/' if child.is_dir() else ''}", name, child))
                except OSError:
                    continue
        return Response(f'<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">{"".join(items)}'
                        "</D:multistatus>", 207, media_type="application/xml; charset=utf-8")

    @app.api_route("/dav", methods=["OPTIONS", "PROPFIND", "GET", "HEAD"])
    @app.api_route("/dav/{path:path}", methods=[
        "OPTIONS", "PROPFIND", "GET", "HEAD", "PUT", "MKCOL", "DELETE", "MOVE", "COPY", "PROPPATCH", "LOCK", "UNLOCK"])
    async def dav(request: Request, path: str = ""):
        # Taken from the raw address, because names may contain an encoded "%" or "#".
        raw = request.scope.get("raw_path", b"").decode("ascii", "ignore").split("?")[0]
        path = raw[len("/dav"):] if raw.startswith("/dav") else quote(path)
        if request.method == "OPTIONS":
            return Response(headers={"DAV": "1", "Allow": "OPTIONS, PROPFIND, GET, HEAD, PUT, MKCOL",
                                     "MS-Author-Via": "DAV"})
        if request.method == "PROPFIND":
            return await run_in_threadpool(listing, path, request.headers.get("depth", "1"))
        target, in_inbox = locate(path)
        if request.method in ("GET", "HEAD"):
            if target is None or not target.is_file():
                raise HTTPException(404, "Not found")
            return FileResponse(target)
        if not in_inbox or target is None or request.method not in ("PUT", "MKCOL"):
            raise HTTPException(403, "The library is read-only. Add music to the Inbox folder.")
        if target == inbox().resolve():
            raise HTTPException(405, "This folder already exists")
        if request.method == "MKCOL":
            if target.exists():
                raise HTTPException(405, "This folder already exists")
            try:
                target.mkdir()
            except OSError as exc:
                raise HTTPException(409, "This folder could not be made") from exc
            return Response(status_code=201)
        check_audio(target.name)
        if not target.parent.is_dir():
            raise HTTPException(409, "The folder does not exist")
        await _receive(request, target)
        return Response(status_code=201)

    return app


class Share:
    """Starts and stops the network server."""

    def __init__(self, db: Database, library: Library, port: int = PORT, host: str = "0.0.0.0"):
        self.db = db
        self.library = library
        self.port = port
        self.host = host
        self.error: str | None = None
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start_if_enabled(self) -> None:
        if self.db.settings()["share_enabled"]:
            self._start()

    def set_enabled(self, enabled: bool) -> None:
        if enabled and not self.db.settings()["share_code"]:
            self.db.save_settings({"share_code": new_code()})
        self.db.save_settings({"share_enabled": enabled})
        self._start() if enabled else self.stop()

    def change_code(self) -> None:
        """Signs out every connected device."""
        self.db.save_settings({"share_code": new_code()})

    def _start(self) -> None:
        with self._lock:
            if self.running:
                return
            self.error = None
            sock = socket.socket()
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                sock.bind((self.host, self.port))
            except OSError:
                sock.close()
                self.error = f"Another program is using port {self.port}, so sharing could not start."
                return
            self._server = uvicorn.Server(uvicorn.Config(
                create_share_app(self.db, self.library), log_config=None, access_log=False,
                timeout_graceful_shutdown=2, server_header=False))
            self._thread = threading.Thread(
                target=self._server.run, kwargs={"sockets": [sock]}, name="share", daemon=True)
            self._thread.start()
            deadline = time.monotonic() + 5
            while not self._server.started and self._thread.is_alive() and time.monotonic() < deadline:
                time.sleep(0.05)

    def stop(self) -> None:
        with self._lock:
            if self._server:
                self._server.should_exit = True
            if self._thread:
                self._thread.join(timeout=5)
            self._server = self._thread = None

    def status(self) -> dict:
        settings = self.db.settings()
        found = addresses() if self.running else []
        links = [f"http://{a}:{self.port}" for a in found]
        code = settings["share_code"]
        return {
            "enabled": settings["share_enabled"], "running": self.running, "error": self.error,
            "code": code if self.running else None, "links": links,
            "qr": segno.make(f"{links[0]}/?code={code}", error="m").svg_data_uri(scale=6, border=3) if links else None,
            "can_upload": bool(settings["inbox"]),
        }
