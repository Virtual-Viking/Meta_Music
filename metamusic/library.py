"""Index of the export folder, plus cover art and audio for the player."""

import base64
import io
import logging
import os
import re
import subprocess
import shutil
import threading
import time
from pathlib import Path

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import ID3
from mutagen.mp4 import MP4
from PIL import Image

from . import tags
from .catalog import NO_WINDOW
from .db import Database
from .exporter import TEMP_PREFIX

log = logging.getLogger("metamusic")
LOSSLESS = {"FLAC", "ALAC", "WAV", "AIFF"}
MEDIA_TYPES = {
    ".mp3": "audio/mpeg", ".flac": "audio/flac", ".m4a": "audio/mp4", ".ogg": "audio/ogg",
    ".opus": "audio/ogg", ".wav": "audio/wav",
}
COVER_SIZES = (96, 600, 1200, 2400)
LARGEST = 3000
MAX_CONVERTED = 20


def audio_details(path: Path) -> dict:
    """Codec and resolution, read from the file itself and not guessed from its name."""
    audio = tags._open(path)
    info, suffix = audio.info, path.suffix.lower()
    if isinstance(audio, MP4):
        codec = "ALAC" if getattr(info, "codec", "").startswith("alac") else "AAC"
    else:
        codec = {".aif": "AIFF", ".ogg": "Opus" if "opus" in type(audio).__name__.lower() else "Vorbis",
                 ".opus": "Opus"}.get(suffix, suffix[1:].upper())
    return {
        "codec": codec,
        "sample_rate": getattr(info, "sample_rate", None) or (48000 if codec == "Opus" else None),
        "bit_depth": (getattr(info, "bits_per_sample", None) or None) if codec in LOSSLESS else None,
        "bitrate": getattr(info, "bitrate", None) or None,
    }


def embedded_art(path: Path) -> bytes | None:
    audio = mutagen.File(path)
    if audio is None:
        return None
    if isinstance(audio, FLAC):
        return audio.pictures[0].data if audio.pictures else None
    if audio.tags is None:
        return None
    if isinstance(audio, MP4):
        return bytes(audio.tags["covr"][0]) if audio.tags.get("covr") else None
    if isinstance(audio.tags, ID3):
        art = audio.tags.getall("APIC")
        return art[0].data if art else None
    blocks = audio.tags.get("metadata_block_picture")
    return Picture(base64.b64decode(blocks[0])).data if blocks else None


def art_size(data: bytes | None) -> int:
    """The shorter side in pixels, or 0 without readable artwork."""
    try:
        return min(Image.open(io.BytesIO(data)).size) if data else 0
    except (OSError, ValueError):
        return 0


def main_colour(art: bytes | None) -> str | None:
    """The most prominent colourful tone in the artwork, as #rrggbb."""
    if not art:
        return None
    try:
        image = Image.open(io.BytesIO(art)).convert("RGB").resize((48, 48))
    except (OSError, ValueError):
        return None
    reduced = image.quantize(8)
    palette = reduced.getpalette()

    def weight(entry):
        count, index = entry
        r, g, b = palette[index * 3:index * 3 + 3]
        return count * (0.15 + (max(r, g, b) - min(r, g, b)) / 255)

    _, index = max(reduced.getcolors(), key=weight)
    return "#%02x%02x%02x" % tuple(palette[index * 3:index * 3 + 3])


class Library:
    def __init__(self, db: Database, cache: Path):
        self.db = db
        self.cache = cache
        self.version = 0
        self.on_change = lambda: None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._scan_lock = threading.Lock()
        self._convert_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="library", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)

    def refresh_soon(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self.scan()
            except Exception:
                log.exception("Library scan failed")
            self._wake.wait(60)

    def scan(self) -> None:
        root = self.db.settings()["export"]
        # An unplugged drive should not empty the library.
        if not root or not Path(root).is_dir():
            return
        with self._scan_lock:
            known = {r["path"]: r for r in self.db.query("SELECT id, path, size, mtime FROM tracks")}
            seen, changed = set(), False
            for folder, _, names in os.walk(root):
                for name in names:
                    path = Path(folder, name)
                    if path.suffix.lower() not in tags.EXTENSIONS or name.startswith(TEMP_PREFIX):
                        continue
                    try:
                        stat = path.stat()
                        seen.add(str(path))
                        old = known.get(str(path))
                        if old and (old["size"], old["mtime"]) == (stat.st_size, stat.st_mtime):
                            continue
                        self._index(path, stat)
                        changed = True
                    except (tags.UnreadableAudio, mutagen.MutagenError, OSError) as exc:
                        log.warning("Skipped %s: %s", path, exc)
                    if self._stop.is_set():
                        return
            for path, row in known.items():
                if path not in seen:
                    self.db.execute("DELETE FROM tracks WHERE id = ?", (row["id"],))
                    changed = True
            if changed:
                self.version += 1
        if changed:
            self.on_change()

    def _index(self, path: Path, stat: os.stat_result) -> None:
        info = tags.read(path)
        found, art = info["tags"], embedded_art(path)
        values = {
            "path": str(path), "size": stat.st_size, "mtime": stat.st_mtime,
            "title": found.get("title") or path.stem,
            "artist": found.get("artist") or "Unknown Artist",
            "album": found.get("album"),
            "albumartist": found.get("albumartist") or found.get("artist") or "Unknown Artist",
            "date": found.get("date"), "track": found.get("track"), "disc": found.get("disc"),
            "genre": found.get("genre"), "duration": info["duration"],
            "mb_album": tags.album_id(path), "art_size": art_size(art), "has_art": bool(art), "colour": main_colour(art), "added": time.time(),
            **audio_details(path),
        }
        updates = ", ".join(f"{k} = excluded.{k}" for k in values if k not in ("path", "added"))
        self.db.execute(
            f"INSERT INTO tracks ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)}) "
            f"ON CONFLICT(path) DO UPDATE SET {updates}", tuple(values.values()))

    def tracks(self) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM tracks ORDER BY albumartist COLLATE NOCASE, date, album COLLATE NOCASE, "
            "disc, track, title COLLATE NOCASE")
        for row in rows:
            row["lossless"] = row["codec"] in LOSSLESS
            row["has_art"] = bool(row["has_art"])
            row["stamp"] = int(row.pop("mtime"))
            large = self.large_art(row["mb_album"])
            if large:
                # A new address, so that windows showing the small version load the large one.
                row["has_art"], row["art_stamp"] = True, f"{row['stamp']}L"
            del row["path"], row["size"]
        return rows

    def _track(self, track_id: int) -> dict | None:
        rows = self.db.query("SELECT * FROM tracks WHERE id = ?", (track_id,))
        return rows[0] if rows and Path(rows[0]["path"]).is_file() else None

    def path(self, track_id: int) -> Path | None:
        track = self._track(track_id)
        return Path(track["path"]) if track else None

    def large_art(self, album: str | None) -> Path | None:
        """The separately downloaded high-resolution artwork, if there is any."""
        if not album or not re.fullmatch(r"[\w-]{1,64}", album):
            return None
        path = self.cache / "artwork" / f"{album}.jpg"
        return path if path.is_file() else None

    def save_large_art(self, album: str, data: bytes) -> bool:
        """Keep artwork for display only. Music files are not touched."""
        try:
            image = Image.open(io.BytesIO(data)).convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError):
            return False
        image.thumbnail((LARGEST, LARGEST), Image.Resampling.LANCZOS)
        target = self.cache / "artwork" / f"{album}.jpg"
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(".tmp")
        image.save(temp, "JPEG", quality=92)
        os.replace(temp, target)
        self.version += 1
        return True

    def cover(self, track_id: int, size: int) -> Path | None:
        """A resized JPEG of the embedded artwork, made once and kept."""
        track = self._track(track_id)
        if not track:
            return None
        large = self.large_art(track["mb_album"])
        if not track["has_art"] and not large:
            return None
        size = next((s for s in COVER_SIZES if s >= size), COVER_SIZES[-1])
        target = self.cache / "covers" / f"{track_id}-{int(track['mtime'])}-{size}{'L' if large else ''}.jpg"
        if not target.is_file():
            art = large.read_bytes() if large else embedded_art(Path(track["path"]))
            if not art:
                return None
            try:
                image = Image.open(io.BytesIO(art)).convert("RGB")
            except (OSError, ValueError):
                return None
            image.thumbnail((size, size), Image.Resampling.LANCZOS)
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_suffix(f".{threading.get_ident()}.tmp")
            image.save(temp, "JPEG", quality=90)
            os.replace(temp, target)
        return target

    def audio(self, track_id: int) -> tuple[Path, str] | None:
        """A playable file. ALAC and AIFF become FLAC, which loses nothing."""
        track = self._track(track_id)
        if not track:
            return None
        source = Path(track["path"])
        if track["codec"] not in ("ALAC", "AIFF"):
            return source, MEDIA_TYPES[source.suffix.lower()]
        target = self.cache / "converted" / f"{track_id}-{int(track['mtime'])}.flac"
        with self._convert_lock:
            if not target.is_file():
                ffmpeg = shutil.which("ffmpeg")
                if not ffmpeg:
                    return None
                target.parent.mkdir(parents=True, exist_ok=True)
                for old in sorted(target.parent.glob("*.flac"), key=lambda p: p.stat().st_mtime)[:-MAX_CONVERTED]:
                    try:
                        old.unlink()
                    except OSError:
                        pass  # still being played
                temp = target.with_suffix(".tmp")
                result = subprocess.run(
                    [ffmpeg, "-v", "error", "-nostdin", "-y", "-i", str(source), "-map", "0:a:0",
                     "-c:a", "flac", "-compression_level", "2", "-f", "flac", str(temp)],
                    capture_output=True, creationflags=NO_WINDOW)
                if result.returncode:
                    log.warning("Could not convert %s: %s", source, result.stderr.decode("utf-8", "replace"))
                    temp.unlink(missing_ok=True)
                    return None
                os.replace(temp, target)
        return target, "audio/flac"
