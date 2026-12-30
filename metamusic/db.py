"""SQLite storage for jobs, export history and settings."""

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    status TEXT NOT NULL,
    confidence REAL,
    error TEXT,
    note TEXT,
    info TEXT,
    candidates TEXT,
    chosen TEXT,
    export_path TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_try REAL NOT NULL DEFAULT 0,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, id);
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL,
    source TEXT NOT NULL,
    export_path TEXT NOT NULL,
    before TEXT NOT NULL,
    after TEXT NOT NULL,
    confidence REAL,
    approved_by TEXT NOT NULL,
    created REAL NOT NULL,
    undone REAL
);
CREATE TABLE IF NOT EXISTS tracks (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    title TEXT NOT NULL,
    artist TEXT NOT NULL,
    album TEXT,
    albumartist TEXT NOT NULL,
    date TEXT,
    track INTEGER,
    disc INTEGER,
    genre TEXT,
    duration REAL NOT NULL,
    codec TEXT NOT NULL,
    sample_rate INTEGER,
    bit_depth INTEGER,
    bitrate INTEGER,
    has_art INTEGER NOT NULL,
    colour TEXT,
    added REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS yt_tracks (
    video_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    artists TEXT NOT NULL,
    album TEXT,
    duration REAL,
    thumbnail TEXT,
    available INTEGER NOT NULL,
    added REAL NOT NULL,
    library_order INTEGER,
    liked_order INTEGER,
    recent_order INTEGER,
    status TEXT NOT NULL DEFAULT 'missing',
    local_id INTEGER,
    mark TEXT
);
CREATE TABLE IF NOT EXISTS yt_playlists (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    position INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS yt_playlist_tracks (
    playlist_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    video_id TEXT NOT NULL,
    PRIMARY KEY (playlist_id, position)
);
CREATE INDEX IF NOT EXISTS yt_playlist_video ON yt_playlist_tracks(video_id);
-- One row per track and day. An empty day means "some time before we started counting".
CREATE TABLE IF NOT EXISTS yt_plays (
    video_id TEXT NOT NULL,
    day TEXT NOT NULL,
    PRIMARY KEY (video_id, day)
);
CREATE TABLE IF NOT EXISTS lyrics (
    key TEXT PRIMARY KEY,
    found INTEGER NOT NULL,
    synced TEXT,
    plain TEXT,
    instrumental INTEGER NOT NULL,
    fetched REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS large_art (id TEXT PRIMARY KEY, saved INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS buy_hidden (key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS releases (
    id TEXT PRIMARY KEY,
    tracks TEXT NOT NULL,
    fetched REAL NOT NULL
);
"""

JSON_COLUMNS = {"info", "candidates", "chosen", "before", "after", "artists"}

DEFAULT_SETTINGS = {
    "inbox": "",
    "export": "",
    "acoustid_key": "",
    "auto_threshold": 0.85,
    "naming": "{albumartist}/{album}/{track} - {title}",
    "fields": [
        "title", "artist", "album", "albumartist", "date",
        "track", "disc", "genre", "isrc", "musicbrainz",
    ],
    "cover_art": True,
    "scan_interval": 10,
    "paused": False,
    "playlist_files": False,
    "theme": "cover",
    "vinyl": "black",
    "large_artwork": True,
    "share_enabled": False,
    "share_code": "",
    "volume": 0.8,
    "equaliser": {"enabled": False, "preset": "Flat", "gains": [0] * 10},
}


def data_dir() -> Path:
    override = os.environ.get("METAMUSIC_DATA")
    base = Path(override) if override else Path(
        os.environ.get("LOCALAPPDATA", Path.home())) / "MetaMusic"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _decode(row: sqlite3.Row) -> dict:
    out = dict(row)
    for key in JSON_COLUMNS & out.keys():
        if out[key] is not None:
            out[key] = json.loads(out[key])
    return out


def _encode(values: dict) -> dict:
    return {
        k: json.dumps(v, ensure_ascii=False) if k in JSON_COLUMNS and v is not None else v
        for k, v in values.items()
    }


class Database:
    def __init__(self, path: Path | str):
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            self._upgrade()

    def _upgrade(self) -> None:
        """Add columns that databases from earlier versions do not have."""
        have = {r["name"] for r in self._conn.execute("PRAGMA table_info(tracks)")}
        for name, kind in (("mb_album", "TEXT"), ("art_size", "INTEGER")):
            if name not in have:
                self._conn.execute(f"ALTER TABLE tracks ADD COLUMN {name} {kind}")
                self._conn.execute("UPDATE tracks SET size = -1")  # read every file again

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def query(self, sql: str, args=()) -> list[dict]:
        with self._lock:
            return [_decode(r) for r in self._conn.execute(sql, args).fetchall()]

    def execute(self, sql: str, args=()) -> sqlite3.Cursor:
        with self._lock, self._conn:
            return self._conn.execute(sql, args)

    @contextmanager
    def batch(self):
        """Several statements that succeed or fail together."""
        with self._lock, self._conn:
            yield self._conn

    encode = staticmethod(_encode)

    # settings

    def settings(self) -> dict:
        saved = {r["key"]: json.loads(r["value"]) for r in self.query("SELECT * FROM settings")}
        return {**DEFAULT_SETTINGS, **saved}

    def save_settings(self, values: dict) -> None:
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT INTO settings VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                [(k, json.dumps(v)) for k, v in values.items()],
            )

    # jobs

    def job(self, job_id: int) -> dict | None:
        rows = self.query("SELECT * FROM jobs WHERE id = ?", (job_id,))
        return rows[0] if rows else None

    def add_or_refresh_job(self, path: str, size: int, mtime: float) -> bool:
        """Queue a file. A file replaced since it was last seen is queued again."""
        now = time.time()
        with self._lock:
            rows = self.query("SELECT id, size, mtime FROM jobs WHERE path = ?", (path,))
            if not rows:
                self.execute(
                    "INSERT INTO jobs (path, size, mtime, status, created, updated) "
                    "VALUES (?, ?, ?, 'waiting', ?, ?)", (path, size, mtime, now, now))
                return True
            if (rows[0]["size"], rows[0]["mtime"]) == (size, mtime):
                return False
            self.update_job(
                rows[0]["id"], size=size, mtime=mtime, status="waiting", confidence=None,
                error=None, note=None, info=None, candidates=None, chosen=None,
                export_path=None, attempts=0, next_try=0)
            return True

    def update_job(self, job_id: int, **values) -> None:
        values = _encode({**values, "updated": time.time()})
        columns = ", ".join(f"{k} = ?" for k in values)
        self.execute(f"UPDATE jobs SET {columns} WHERE id = ?", (*values.values(), job_id))

    def transition(self, job_id: int, allowed: tuple[str, ...], **values) -> bool:
        """Update a job only if it is still in one of the allowed states."""
        values = _encode({**values, "updated": time.time()})
        columns = ", ".join(f"{k} = ?" for k in values)
        marks = ", ".join("?" for _ in allowed)
        cur = self.execute(
            f"UPDATE jobs SET {columns} WHERE id = ? AND status IN ({marks})",
            (*values.values(), job_id, *allowed))
        return cur.rowcount == 1

    def recover(self) -> None:
        """Return jobs interrupted by a shutdown to the queue."""
        self.execute("UPDATE jobs SET status = 'waiting' WHERE status = 'identifying'")
        self.execute("UPDATE jobs SET status = 'approved' WHERE status = 'exporting'")

    def next_job(self, include_waiting: bool) -> dict | None:
        # Approved jobs come first: someone is waiting on them.
        states = "('approved', 'waiting')" if include_waiting else "('approved')"
        rows = self.query(
            f"SELECT * FROM jobs WHERE status IN {states} AND next_try <= ? "
            "ORDER BY status = 'waiting', id LIMIT 1", (time.time(),))
        return rows[0] if rows else None

    def counts(self) -> dict[str, int]:
        return {r["status"]: r["n"] for r in self.query(
            "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")}

    # history

    def add_history(self, **values) -> int:
        values = _encode({**values, "created": time.time()})
        marks = ", ".join("?" for _ in values)
        return self.execute(
            f"INSERT INTO history ({', '.join(values)}) VALUES ({marks})",
            tuple(values.values())).lastrowid
