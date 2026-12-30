"""Background threads that watch the inbox and process the queue."""

import logging
import os
import threading
import time
from pathlib import Path

from . import exporter, identify, tags
from .catalog import Catalog, SetupError, TemporaryError
from .db import Database

log = logging.getLogger("metamusic")


class Worker:
    settle = 10  # seconds a file must stay unchanged; slow downloads pause for a moment now and then

    def __init__(self, db: Database, catalog: Catalog, on_export=lambda: None):
        self.db = db
        self.catalog = catalog
        self.on_export = on_export
        self.notice: str | None = None
        self.current: dict | None = None
        self.last_scan: float | None = None
        self._pending: dict[str, tuple[tuple[int, float], float]] = {}
        self._stop = threading.Event()
        self._scan_now = threading.Event()
        self._work = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        self.db.recover()
        for target in (self._scan_loop, self._work_loop):
            thread = threading.Thread(target=target, name=target.__name__, daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self) -> None:
        self._stop.set()
        self._scan_now.set()
        self._work.set()
        for thread in self._threads:
            thread.join(timeout=5)

    def scan_soon(self) -> None:
        self._scan_now.set()

    def wake(self) -> None:
        self._work.set()

    # scanning

    def _scan_loop(self) -> None:
        while not self._stop.is_set():
            settings = self.db.settings()
            if not settings["paused"]:
                try:
                    self.scan(settings)
                except Exception:
                    log.exception("Inbox scan failed")
            # Files still settling get a quick second look.
            self._scan_now.wait(2 if self._pending else settings["scan_interval"])
            self._scan_now.clear()

    def scan(self, settings: dict) -> int:
        """Queue audio files that have stopped changing since the previous scan."""
        if not settings["inbox"] or not settings["export"]:
            return 0
        inbox = Path(settings["inbox"])
        if not inbox.is_dir():
            self.notice = f"The inbox folder is not available: {inbox}"
            return 0
        if self.notice and self.notice.startswith("The inbox folder"):
            self.notice = None
        known = {r["path"]: (r["size"], r["mtime"]) for r in self.db.query(
            "SELECT path, size, mtime FROM jobs")}
        pending, added = {}, 0
        for folder, _, names in os.walk(inbox):
            for name in names:
                path = Path(folder, name)
                if path.suffix.lower() not in tags.EXTENSIONS or name.startswith("."):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                stamp = (stat.st_size, stat.st_mtime)
                if known.get(str(path)) == stamp:
                    continue
                seen, since = self._pending.get(str(path), (None, 0.0))
                if seen != stamp:
                    pending[str(path)] = (stamp, time.monotonic())
                    continue
                if time.monotonic() - since < self.settle or not self._readable(path):
                    pending[str(path)] = (stamp, since)
                    continue
                added += self.db.add_or_refresh_job(str(path), *stamp)
        self._pending = pending
        self.last_scan = time.time()
        if added:
            self.wake()
        return added

    @staticmethod
    def _readable(path: Path) -> bool:
        try:
            with open(path, "rb"):
                return True
        except OSError:
            return False  # still being copied or locked by another program

    # processing

    def _work_loop(self) -> None:
        while not self._stop.is_set():
            self._work.clear()
            try:
                busy = self.step()
            except Exception:
                log.exception("Worker step failed")
                busy = False
            if not busy:
                self._work.wait(2)

    def step(self) -> bool:
        """Process one job. Returns False when there is nothing to do."""
        settings = self.db.settings()
        job = self.db.next_job(include_waiting=not settings["paused"])
        if not job:
            return False
        self.current = {"id": job["id"], "name": Path(job["path"]).name}
        try:
            if job["status"] == "approved":
                self._export(job, job["chosen"], settings, "you")
            else:
                self._identify(job, settings)
        except SetupError as exc:
            self.notice = str(exc)
            self.db.save_settings({"paused": True})
            self.db.update_job(job["id"], status="waiting")
        except TemporaryError as exc:
            self._retry_later(job, str(exc))
        except (tags.UnreadableAudio, exporter.ExportError) as exc:
            self.db.update_job(job["id"], status="failed", error=str(exc))
        except Exception as exc:
            log.exception("Job %s failed", job["id"])
            self.db.update_job(job["id"], status="failed", error=f"Unexpected error: {exc}")
        finally:
            self.current = None
        return True

    def _retry_later(self, job: dict, message: str) -> None:
        # The file is fine, so it stays queued however long the outage lasts.
        attempts = job["attempts"] + 1
        self.db.update_job(
            job["id"], status=job["status"], attempts=attempts, error=f"{message}. Will try again.",
            next_try=time.time() + min(900, 15 * 2 ** min(attempts, 6)))

    def _identify(self, job: dict, settings: dict) -> None:
        path = Path(job["path"])
        if not path.is_file():
            self.db.update_job(job["id"], status="failed", error="The file is no longer in the inbox")
            return
        if not self.db.transition(job["id"], ("waiting",), status="identifying", error=None):
            return
        found = identify.identify(
            path, Path(settings["inbox"]), settings["acoustid_key"], self.catalog)
        best = found["candidates"][0] if found["candidates"] else None
        self.db.update_job(
            job["id"], info=found["info"], candidates=found["candidates"], note=found["note"],
            confidence=best["confidence"] if best else None)
        if best and best["confidence"] >= settings["auto_threshold"]:
            self._export(job, best, settings, "auto", before=found["info"]["tags"])
        else:
            self.db.update_job(job["id"], status="review")

    def _replace_earlier(self, job: dict, target: Path, source: Path, meta: dict, settings: dict) -> Path:
        """A file that changed is exported again. Its earlier export may be incomplete, so it goes."""
        root = Path(settings["export"])
        for entry in self.db.query(
                "SELECT id, export_path FROM history WHERE job_id = ? AND undone IS NULL", (job["id"],)):
            try:
                exporter.remove_export(Path(entry["export_path"]), source, root)
            except exporter.ExportError as exc:
                log.warning("Kept an earlier export of %s: %s", source.name, exc)
                continue
            self.db.execute("UPDATE history SET undone = ? WHERE id = ?", (time.time(), entry["id"]))
        return exporter.settle_name(target, root / exporter.relative_path(settings["naming"], meta, source.suffix))

    def _export(self, job: dict, chosen: dict, settings: dict, approved_by: str,
                before: dict | None = None) -> None:
        if not settings["export"]:
            raise SetupError("Choose an export folder in Settings.")
        self.db.update_job(job["id"], status="exporting", chosen=chosen, error=None)
        meta, source = chosen["meta"], Path(job["path"])
        cover = None
        if settings["cover_art"]:
            cover = self.catalog.cover(meta.get("mb_album"), meta.get("mb_releasegroup"))
        target = self._replace_earlier(job, exporter.export(source, meta, settings, cover), source, meta, settings)
        if before is None:
            before = (job["info"] or {}).get("tags", {})
        self.db.add_history(
            job_id=job["id"], source=str(source), export_path=str(target), before=before,
            after=tags.read(target)["tags"], confidence=chosen["confidence"],
            approved_by=approved_by)
        self.db.update_job(
            job["id"], status="done", export_path=str(target), confidence=chosen["confidence"])
        self.on_export()
