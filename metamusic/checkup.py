"""Find low-quality files, repeated songs and small artwork in the library."""

import logging
import os
import shutil
import threading
import uuid
from collections import defaultdict
from pathlib import Path

from . import tags
from .catalog import Catalog
from .compare import song_key
from .db import Database
from .exporter import TEMP_PREFIX
from .library import Library, art_size

log = logging.getLogger("metamusic")
LOW_BITRATE = {"MP3": 190_000, "AAC": 125_000, "Vorbis": 125_000, "Opus": 95_000}
SMALL_ART = 600
SAME_LENGTH = 4


class Checkup:
    def __init__(self, db: Database, library: Library, catalog: Catalog):
        self.db = db
        self.library = library
        self.catalog = catalog
        self.progress: dict | None = None
        self.result: str | None = None
        self._no_better: set[int] = set()
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def stop(self) -> None:
        self._stop.set()

    def report(self) -> dict:
        tracks = self.library.tracks()
        low = [t["id"] for t in tracks if t["bitrate"] and t["bitrate"] < LOW_BITRATE.get(t["codec"], 0)]
        groups = defaultdict(list)
        for t in tracks:
            groups[song_key({"title": t["title"], "artists": [t["artist"]]})].append(t)
        repeats = []
        for group in groups.values():
            group.sort(key=lambda t: t["duration"])
            run = group[:1]
            for t in group[1:] + [None]:
                if t and t["duration"] - run[-1]["duration"] <= SAME_LENGTH:
                    run.append(t)
                    continue
                if len(run) > 1:
                    # Best quality first.
                    run.sort(key=lambda x: (x["lossless"], x["sample_rate"] or 0, x["bitrate"] or 0), reverse=True)
                    repeats.append([x["id"] for x in run])
                run = [t]
        small = [t["id"] for t in tracks
                 if (t["art_size"] or 0) < SMALL_ART and t["mb_album"] and t["id"] not in self._no_better]
        return {"low": low, "repeats": repeats, "small_art": small,
                "progress": self.progress, "result": self.result}

    def improve_artwork(self) -> None:
        """Replace small artwork in the background."""
        with self._lock:
            if self.progress:
                return
            ids = self.report()["small_art"]
            self.result = None
            self.progress = {"done": 0, "total": len(ids)}
        threading.Thread(target=self._improve, args=(ids,), name="artwork", daemon=True).start()

    def _improve(self, ids: list[int]) -> None:
        changed = busy = 0
        covers: dict[str, tuple[bytes, str] | None] = {}  # one download per album
        try:
            for done, id_ in enumerate(ids):
                if self._stop.is_set():
                    return
                self.progress = {"done": done, "total": len(ids)}
                rows = self.db.query("SELECT path, art_size, mb_album FROM tracks WHERE id = ?", (id_,))
                if not rows:
                    continue
                album = rows[0]["mb_album"]
                if album not in covers:
                    covers[album] = self.catalog.cover(album, None)
                cover = covers[album]
                if not cover or art_size(cover[0]) <= (rows[0]["art_size"] or 0):
                    self._no_better.add(id_)
                    continue
                try:
                    self._replace(Path(rows[0]["path"]), cover)
                    changed += 1
                except (OSError, tags.UnreadableAudio) as exc:
                    log.warning("Artwork not replaced in %s: %s", rows[0]["path"], exc)
                    busy += 1
            self.result = f"Improved {changed} of {len(ids)}."
            if busy:
                self.result += f" {busy} could not be changed, possibly because they are playing. Try again later."
            elif changed < len(ids):
                self.result += " No larger image was found for the rest."
        except Exception:
            log.exception("Artwork step failed")
            self.result = "The artwork could not be updated."
        finally:
            self.progress = None
            if changed:
                self.library.refresh_soon()

    @staticmethod
    def _replace(path: Path, cover: tuple[bytes, str]) -> None:
        # Work on a copy, so a failure can never damage the music file.
        temp = path.with_name(f"{TEMP_PREFIX}{uuid.uuid4().hex}{path.suffix.lower()}")
        try:
            shutil.copyfile(path, temp)
            tags.write(temp, {}, [], cover)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
