"""Local HTTP API and interface host."""

import sys
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, exporter, identify
from .catalog import Catalog, TemporaryError
from .checkup import Checkup
from .collection import Collection
from .db import DEFAULT_SETTINGS, Database, data_dir
from .library import Library
from .remove import remove_job, remove_tracks
from .lyrics import Lyrics
from .share import Share
from .worker import Worker
from .youtube import OfflineError, SignInError, YouTubeMusic

# PyInstaller unpacks bundled files under sys._MEIPASS.
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
DIST = ROOT / "frontend" / "dist"
LOCAL_HOSTS = {"127.0.0.1", "localhost"}
ACTIVE = ("identifying", "exporting")


class Equaliser(BaseModel):
    enabled: bool
    preset: str = Field(max_length=40)
    gains: list[Annotated[float, Field(ge=-12, le=12)]] = Field(min_length=10, max_length=10)


class SettingsUpdate(BaseModel):
    inbox: str | None = None
    export: str | None = None
    acoustid_key: str | None = None
    auto_threshold: float | None = Field(None, ge=0.5, le=1)
    naming: str | None = None
    fields: list[str] | None = None
    cover_art: bool | None = None
    scan_interval: int | None = Field(None, ge=3, le=3600)
    volume: float | None = Field(None, ge=0, le=1)
    equaliser: Equaliser | None = None
    theme: Literal["cover", "black", "graphite", "silver", "blue", "brown", "white"] | None = None
    vinyl: str | None = Field(None, max_length=40, pattern=r"^[a-z-]+$")
    large_artwork: bool | None = None


class Approval(BaseModel):
    candidate: int = Field(ge=0)


class ManualSearch(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    artist: str = Field("", max_length=300)


class PastedSignIn(BaseModel):
    text: str = Field(min_length=20, max_length=100_000)


class Mark(BaseModel):
    mark: Literal["offline", "missing"] | None


class Tracks(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=1000)


class Hide(BaseModel):
    key: str = Field(min_length=1, max_length=1000)
    hidden: bool


class Switch(BaseModel):
    enabled: bool


def _check_folders(inbox: str, export: str) -> None:
    for label, value in (("Inbox", inbox), ("Export", export)):
        if value and not Path(value).is_absolute():
            raise HTTPException(422, f"{label} must be a full path, such as D:\\Music\\{label}")
    if inbox and not Path(inbox).is_dir():
        raise HTTPException(422, "The inbox folder does not exist")
    if inbox and export:
        a, b = Path(inbox).resolve(), Path(export).resolve()
        if a == b or a.is_relative_to(b) or b.is_relative_to(a):
            raise HTTPException(422, "Inbox and export must be separate folders, not one inside the other")
    if export:
        try:
            Path(export).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise HTTPException(422, f"Could not create the export folder: {exc.strerror}") from exc


def create_app(db: Database, catalog: Catalog, shell=None, run_worker: bool = True,
               cache: Path | None = None, youtube_client=None, lyrics_transport=None) -> FastAPI:
    """shell is the desktop window, when there is one."""
    cache = cache or data_dir() / "cache"
    library = Library(db, cache)
    youtube = YouTubeMusic(db, library, cache.parent, shell,
                           **({"client": youtube_client} if youtube_client else {}))
    collection = Collection(db, library, catalog, youtube)
    share = Share(db, library)
    checkup = Checkup(db, library, catalog)
    lyrics = Lyrics(db, lyrics_transport)
    worker = Worker(db, catalog, on_export=library.refresh_soon)

    @asynccontextmanager
    async def lifespan(_app):
        if run_worker:
            worker.start()
            youtube.start()
            library.start()
            collection.start()
            share.start_if_enabled()
        yield
        worker.stop()
        library.stop()
        youtube.stop()
        collection.stop()
        share.stop()
        checkup.stop()
        lyrics.close()
        catalog.close()

    app = FastAPI(title="Meta Music", version=__version__, lifespan=lifespan)
    app.state.worker = worker
    app.state.library = library
    app.state.youtube = youtube
    app.state.collection = collection
    app.state.checkup = checkup

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # Stops other websites open in the browser from driving this app.
        origin = request.headers.get("origin")
        host = urlsplit(f"//{request.headers.get('host', '')}").hostname
        if host not in LOCAL_HOSTS or (origin and urlsplit(origin).hostname not in LOCAL_HOSTS):
            return JSONResponse({"detail": "Not allowed"}, 403)
        return await call_next(request)

    def get_job(job_id: int) -> dict:
        job = db.job(job_id)
        if not job:
            raise HTTPException(404, "That file is no longer in the list")
        return job

    @app.get("/api/status")
    def status():
        settings = db.settings()
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        today = db.query(
            "SELECT COUNT(*) AS exported, COALESCE(SUM(approved_by = 'auto'), 0) AS auto "
            "FROM history WHERE created >= ? AND undone IS NULL", (midnight,))[0]
        return {
            "version": __version__,
            "paused": settings["paused"],
            "configured": bool(settings["inbox"] and settings["export"]),
            "has_key": bool(settings["acoustid_key"]),
            "current": worker.current,
            "notice": worker.notice,
            "last_scan": worker.last_scan,
            "counts": db.counts(),
            "today": today,
            "library_version": library.version,
            "desktop": shell is not None,
        }

    @app.get("/api/jobs")
    def jobs(status: str | None = None, limit: int = 100, offset: int = 0):
        where, args = "WHERE status != 'removed'", []
        if status:
            states = status.split(",")
            where = f"WHERE status IN ({', '.join('?' for _ in states)})"
            args = states
        return db.query(
            f"SELECT * FROM jobs {where} ORDER BY updated DESC, id DESC LIMIT ? OFFSET ?",
            (*args, min(max(limit, 1), 500), max(offset, 0)))

    @app.post("/api/jobs/{job_id}/approve")
    def approve(job_id: int, body: Approval):
        job = get_job(job_id)
        candidates = job["candidates"] or []
        if body.candidate >= len(candidates):
            raise HTTPException(422, "That match is no longer available")
        if not db.transition(job_id, ("review",), status="approved",
                             chosen=candidates[body.candidate], attempts=0, next_try=0):
            raise HTTPException(409, "This file is no longer waiting for review")
        worker.wake()
        return get_job(job_id)

    @app.post("/api/jobs/{job_id}/ignore")
    def ignore(job_id: int):
        get_job(job_id)
        if not db.transition(job_id, ("review", "failed", "waiting"), status="ignored"):
            raise HTTPException(409, "This file is being processed or is already finished")
        return get_job(job_id)

    @app.post("/api/jobs/{job_id}/retry")
    def retry(job_id: int):
        get_job(job_id)
        if not db.transition(job_id, ("review", "failed", "ignored", "removed"), status="waiting",
                             error=None, attempts=0, next_try=0):
            raise HTTPException(409, "This file is being processed or is already finished")
        worker.wake()
        return get_job(job_id)

    @app.post("/api/jobs/{job_id}/remove")
    def remove(job_id: int):
        try:
            remove_job(db, library, get_job(job_id))
        except exporter.ExportError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/jobs/{job_id}/search")
    def search(job_id: int, body: ManualSearch):
        job = get_job(job_id)
        if job["status"] != "review" or not job["info"]:
            raise HTTPException(409, "This file is not waiting for review")
        inbox = db.settings()["inbox"]
        hints = {
            **identify.build_hints(
                Path(job["path"]), Path(inbox) if inbox else None, job["info"]["tags"]),
            "title": body.title, "artist": body.artist or None}
        try:
            found = identify.search_text(
                catalog, body.title, body.artist or None, hints, job["info"]["duration"])
        except TemporaryError as exc:
            raise HTTPException(503, f"{exc}. Try again in a moment.") from exc
        if not found:
            raise HTTPException(404, "No matches found. Try a simpler title or check the spelling.")
        ranked = identify.rank(found)
        if not db.transition(job_id, ("review",), candidates=ranked, note=None,
                             confidence=ranked[0]["confidence"]):
            raise HTTPException(409, "This file is no longer waiting for review")
        return get_job(job_id)

    @app.get("/api/history")
    def history(limit: int = 100, offset: int = 0):
        return db.query("SELECT * FROM history ORDER BY id DESC LIMIT ? OFFSET ?",
                        (min(max(limit, 1), 500), max(offset, 0)))

    @app.post("/api/history/{entry_id}/undo")
    def undo(entry_id: int):
        rows = db.query("SELECT * FROM history WHERE id = ?", (entry_id,))
        if not rows:
            raise HTTPException(404, "That change is no longer in the history")
        entry = rows[0]
        if entry["undone"]:
            raise HTTPException(409, "This change was already undone")
        try:
            exporter.remove_export(
                Path(entry["export_path"]), Path(entry["source"]), Path(db.settings()["export"]))
        except exporter.ExportError as exc:
            raise HTTPException(409, str(exc)) from exc
        db.execute("UPDATE history SET undone = ? WHERE id = ?", (time.time(), entry_id))
        db.transition(entry["job_id"], ("done",), status="review", export_path=None, chosen=None)
        library.refresh_soon()
        return {"ok": True}

    @app.get("/api/settings")
    def get_settings():
        return db.settings()

    @app.put("/api/settings")
    def put_settings(body: SettingsUpdate):
        values = body.model_dump(exclude_none=True)
        for key in ("inbox", "export", "acoustid_key", "naming"):
            if key in values:
                values[key] = values[key].strip().strip('"')
        merged = {**db.settings(), **values}
        if "inbox" in values or "export" in values:
            _check_folders(merged["inbox"], merged["export"])
        if "naming" in values:
            try:
                exporter.check_template(values["naming"])
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        if "fields" in values:
            unknown = set(values["fields"]) - set(DEFAULT_SETTINGS["fields"])
            if unknown:
                raise HTTPException(422, f"Unknown tag field: {sorted(unknown)[0]}")
        db.save_settings(values)
        if "theme" in values and shell is not None:
            shell.set_theme(values["theme"])
        if values.keys() - {"volume", "equaliser", "theme", "vinyl"}:
            worker.notice = None
            worker.scan_soon()
            library.refresh_soon()
        return db.settings()

    @app.post("/api/worker/{action}")
    def control(action: str):
        if action in ("pause", "resume"):
            db.save_settings({"paused": action == "pause"})
            if action == "resume":
                worker.notice = None
                worker.scan_soon()
                worker.wake()
        elif action == "scan":
            worker.scan_soon()
        else:
            raise HTTPException(404, "Unknown action")
        return {"ok": True}

    @app.get("/api/library")
    def library_tracks():
        return library.tracks()

    @app.post("/api/library/remove")
    def remove_from_library(body: Tracks):
        return remove_tracks(db, library, body.ids)

    @app.get("/api/library/{track_id}/cover")
    def cover(track_id: int, size: int = 600):
        path = library.cover(track_id, size)
        if not path:
            raise HTTPException(404, "This track has no artwork")
        return FileResponse(path, headers={"Cache-Control": "max-age=31536000, immutable"})

    @app.get("/api/library/{track_id}/audio")
    def audio(track_id: int):
        found = library.audio(track_id)
        if not found:
            raise HTTPException(404, "This track could not be opened")
        return FileResponse(found[0], media_type=found[1], headers={"Cache-Control": "no-cache"})

    @app.get("/api/library/{track_id}/lyrics")
    def track_lyrics(track_id: int):
        try:
            found = lyrics.get(track_id)
        except TemporaryError as exc:
            raise HTTPException(503, f"{exc}. Try again in a moment.") from exc
        if found is None:
            raise HTTPException(404, "That track is no longer in the library")
        return found

    @app.post("/api/library/{track_id}/reveal")
    def reveal(track_id: int):
        path = library.path(track_id)
        if shell is None or not path:
            raise HTTPException(404, "This file can't be shown")
        shell.reveal(path)
        return {"ok": True}

    @app.get("/api/checkup")
    def get_checkup():
        return checkup.report()

    @app.post("/api/checkup/artwork")
    def improve_artwork():
        checkup.improve_artwork()
        return {"ok": True}

    @app.get("/api/autostart")
    def get_autostart():
        available = shell is not None and shell.can_autostart
        return {"available": available, "enabled": available and shell.autostart}

    @app.post("/api/autostart")
    def set_autostart(body: Switch):
        if shell is None or not shell.can_autostart:
            raise HTTPException(404, "Only available in the Windows app")
        shell.set_autostart(body.enabled)
        return {"ok": True}

    @app.get("/api/youtube")
    def youtube_status():
        return youtube.status()

    @app.get("/api/youtube/tracks")
    def youtube_tracks(view: str):
        return youtube.tracks(view)

    @app.post("/api/youtube/connect")
    def youtube_connect():
        if shell is None:
            raise HTTPException(409, "Signing in needs the Windows app")
        youtube.connect_window()
        return {"ok": True}

    @app.post("/api/youtube/paste")
    def youtube_paste(body: PastedSignIn):
        try:
            youtube.connect_text(body.text)
        except SignInError as exc:
            raise HTTPException(422, str(exc)) from exc
        except OfflineError as exc:
            raise HTTPException(503, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/youtube/sync")
    def youtube_sync():
        youtube.sync_soon()
        return {"ok": True}

    @app.post("/api/youtube/disconnect")
    def youtube_disconnect():
        youtube.disconnect()
        return {"ok": True}

    @app.post("/api/youtube/tracks/{video_id}/mark")
    def youtube_mark(video_id: str, body: Mark):
        if not youtube.mark(video_id, body.mark):
            raise HTTPException(404, "That track is no longer in the list")
        return {"ok": True}

    @app.get("/api/collection/buy")
    def buy_list():
        return collection.buy_list()

    @app.post("/api/collection/buy/hide")
    def buy_hide(body: Hide):
        collection.hide(body.key, body.hidden)
        return {"ok": True}

    @app.get("/api/collection/albums")
    def albums():
        return collection.albums()

    @app.get("/api/collection/playlists")
    def playlists():
        return {"playlists": collection.playlists(), "files": db.settings()["playlist_files"]}

    @app.post("/api/collection/playlists/files")
    def playlist_files(body: Switch):
        db.save_settings({"playlist_files": body.enabled})
        try:
            collection.write_playlists()
        except OSError as exc:
            raise HTTPException(409, f"Could not write the playlist files: {exc.strerror}") from exc
        return {"ok": True}

    @app.get("/api/share")
    def share_status():
        return share.status()

    @app.post("/api/share")
    def share_switch(body: Switch):
        share.set_enabled(body.enabled)
        return share.status()

    @app.post("/api/share/code")
    def share_code():
        share.change_code()
        return share.status()

    @app.post("/api/window/{action}")
    def window(action: str):
        if shell is None or action not in ("show", "fullscreen", "folder", "quit"):
            raise HTTPException(404, "Only available in the Windows app")
        return {"ok": True, "result": getattr(shell, action)()}

    if DIST.is_dir():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

        @app.get("/")
        def index():
            return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})

    return app
