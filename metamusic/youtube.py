"""YouTube Music: account connection, background sync and comparison with local files."""

import logging
import re
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import requests
from ytmusicapi import YTMusic
from ytmusicapi.exceptions import YTMusicServerError

from . import vault
from .compare import LocalIndex
from .db import Database
from .library import Library

log = logging.getLogger("metamusic")
EVERYTHING = 100_000
FULL_SYNC = 6 * 3600
HISTORY_SYNC = 3600
KEY_COOKIE = "__Secure-3PAPISID"
SPECIAL_PLAYLISTS = {"LM", "SE"}  # liked songs are read separately; the other is podcast episodes


class SignInError(Exception):
    """The account could not be connected, or the session has ended."""


class OfflineError(Exception):
    pass


def cookie_from_text(text: str) -> tuple[str, str]:
    """Find the cookie and account number in copied headers, fetch code or a cURL command."""
    text = text.replace("^\"", "\"").replace("^%^", "%").replace("^&", "&")
    patterns = (
        r"(?:-b|--cookie)\s+(['\"])(?P<v>.+?)\1",
        r"-H\s+(['\"])cookie:\s*(?P<v>.+?)\1",
        r"\"cookie\"\s*:\s*\"(?P<v>(?:[^\"\\]|\\.)+)\"",
        r"^\s*cookie:?\s*\n?\s*(?P<v>\S.*)$",
        r"^(?P<v>.*__Secure-3PAPISID=.*)$",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, text, re.I | re.M):
            value = match["v"].strip()
            if f"{KEY_COOKIE}=" in value:
                user = re.search(r"x-goog-authuser['\"]?\s*:?\s*['\"]?\s*(\d+)", text, re.I)
                return value, user[1] if user else "0"
    raise SignInError(
        "That text has no YouTube Music sign-in. Make sure you were signed in and copied a "
        "“browse” request from music.youtube.com.")


def make_headers(cookie: str, user: str = "0") -> dict:
    return {
        "accept": "*/*", "content-type": "application/json", "origin": "https://music.youtube.com",
        "x-goog-authuser": user, "cookie": cookie,
        # Marks this as a browser session. ytmusicapi signs each request itself.
        "authorization": "SAPISIDHASH",
    }


def parse_track(item: dict) -> dict | None:
    video_id = item.get("videoId")
    if not video_id or not item.get("title") or "EPISODE" in (item.get("videoType") or ""):
        return None
    seconds = item.get("duration_seconds")
    if not seconds and item.get("duration"):
        seconds = 0
        for part in str(item["duration"]).split(":"):
            seconds = seconds * 60 + int(part) if part.isdigit() else seconds
    album = item.get("album")
    thumbnails = item.get("thumbnails") or []
    return {
        "video_id": video_id,
        "title": item["title"],
        "artists": [a["name"] for a in item.get("artists") or [] if a.get("name")],
        "album": album.get("name") if isinstance(album, dict) else album,
        "duration": seconds or None,
        "thumbnail": re.sub(r"=w\d+-h\d+", "=w226-h226", thumbnails[-1]["url"]) if thumbnails else None,
        "available": item.get("isAvailable") is not False,
    }


class YouTubeMusic:
    def __init__(self, db: Database, library: Library, folder: Path, shell=None, client=YTMusic):
        self.db = db
        self.library = library
        self.shell = shell
        self._make_client = client
        self._file = folder / "youtube.bin"
        self._session = vault.load(self._file)
        self._client = None
        self.error: str | None = None
        self.step: str | None = None
        self.connecting = False
        self.version = 0
        self._full_due = 0.0
        self._history_due = 0.0
        self._rematch = True
        self.on_match = lambda: None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()  # one conversation with YouTube at a time
        self._thread: threading.Thread | None = None

    # connection

    @property
    def account(self) -> dict | None:
        return self._session["account"] if self._session else None

    def _open(self, headers: dict):
        try:
            client = self._make_client(dict(headers))
            info = client.get_account_info()
        except requests.RequestException as exc:
            raise OfflineError("Could not reach YouTube Music. Check your connection.") from exc
        except YTMusicServerError as exc:
            if re.search(r"HTTP (429|5\d\d)", str(exc)):
                raise OfflineError("YouTube Music is busy. It will be tried again later.") from exc
            log.warning("Sign-in refused: %.120s", exc)
            raise SignInError("YouTube Music did not accept this sign-in.") from exc
        except Exception as exc:
            log.warning("Account check failed: %.120r", exc)
            raise SignInError("YouTube Music did not accept this sign-in.") from exc
        if not info.get("accountName"):
            raise SignInError("YouTube Music did not accept this sign-in.")
        account = {"name": info["accountName"], "handle": info.get("channelHandle"),
                   "photo": info.get("accountPhotoUrl")}
        return client, account

    def _connect(self, cookie: str, user: str, method: str) -> None:
        headers = make_headers(cookie, user)
        client, account = self._open(headers)
        with self._lock:
            old = self.account
            if old and (old["handle"], old["name"]) != (account["handle"], account["name"]):
                self._clear()
            self._client = client
            self._session = {"headers": headers, "method": method, "account": account}
            vault.save(self._file, self._session)
            self.error = None
            self._full_due = 0
        self.version += 1
        self._wake.set()

    def connect_text(self, text: str) -> None:
        self._connect(*cookie_from_text(text), "browser")

    def connect_window(self) -> None:
        """Open the Google sign-in window. Returns at once; progress shows in status()."""
        if self.connecting:
            return
        self.connecting, self.error = True, None

        def run():
            try:
                cookie = self.shell.youtube_cookie(interactive=True)
                if cookie:
                    self._connect(cookie, "0", "window")
            except (SignInError, OfflineError) as exc:
                self.error = str(exc)
            except Exception:
                log.exception("Sign-in window failed")
                self.error = "The sign-in window could not be opened."
            finally:
                self.connecting = False

        threading.Thread(target=run, name="youtube-sign-in", daemon=True).start()

    def disconnect(self) -> None:
        with self._lock:
            self._session = self._client = self.error = None
            self._file.unlink(missing_ok=True)
            self._clear()
        if self.shell:
            self.shell.clear_cookies()
        self.version += 1

    def _clear(self) -> None:
        with self.db.batch() as conn:
            for table in ("yt_tracks", "yt_playlists", "yt_playlist_tracks", "yt_plays"):
                conn.execute(f"DELETE FROM {table}")
        self.db.save_settings({"youtube_synced": None})

    def _ensure_client(self):
        if self._client is None:
            try:
                self._client, _ = self._open(self._session["headers"])
            except SignInError:
                # The app's own browser profile may hold a newer session than the saved one.
                cookie = None
                if self.shell and self._session["method"] == "window":
                    cookie = self.shell.youtube_cookie(interactive=False)
                if not cookie:
                    raise
                headers = make_headers(cookie)
                self._client, _ = self._open(headers)
                self._session = {**self._session, "headers": headers}
                vault.save(self._file, self._session)
        return self._client

    # background work

    def start(self) -> None:
        self.library.on_change = self.rematch_soon
        self._thread = threading.Thread(target=self._loop, name="youtube", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=3)

    def sync_soon(self) -> None:
        self._full_due = 0
        self._wake.set()

    def rematch_soon(self) -> None:
        self._rematch = True
        self._wake.set()

    def _loop(self) -> None:
        saved = self.db.settings().get("youtube_synced")
        if saved:
            self._full_due = saved + FULL_SYNC
        while not self._stop.is_set():
            self._wake.clear()
            try:
                now = time.time()
                if self._session and now >= self._full_due:
                    self.sync()
                elif self._session and now >= self._history_due:
                    self.sync(history_only=True)
                if self._rematch:
                    self._rematch = False
                    self.match()
            except Exception:
                log.exception("YouTube Music step failed")
            self._wake.wait(30)

    def sync(self, history_only: bool = False) -> None:
        with self._lock:
            if not self._session:
                return
            # Set first, so that a failure waits its turn instead of retrying at once.
            now = time.time()
            self._history_due = now + HISTORY_SYNC
            if not history_only:
                self._full_due = now + FULL_SYNC
            problems = []
            try:
                self.step = "Connecting"
                if not history_only:
                    self._client = None  # confirms the session is still valid
                client = self._ensure_client()
                jobs = [("recent plays", self._sync_history)]
                if not history_only:
                    jobs += [("library", self._sync_library), ("liked songs", self._sync_liked),
                             ("playlists", self._sync_playlists)]
                for name, job in jobs:
                    if self._stop.is_set():
                        return
                    self.step = f"Reading {name}"
                    try:
                        job(client)
                        self._rematch = True
                    except requests.RequestException as exc:
                        raise OfflineError("Could not reach YouTube Music. Check your connection.") from exc
                    except Exception:
                        # Keep what we already have for this part.
                        log.exception("Could not read %s", name)
                        problems.append(name)
                if not history_only:
                    self.db.save_settings({"youtube_synced": time.time()})
                    self._remove_unused()
                self.error = f"Could not update your {' or '.join(problems)}." if problems else None
            except SignInError:
                self._client = None
                self.error = "Your YouTube Music session has ended. Connect again to keep syncing."
            except OfflineError as exc:
                self._client = None
                self._full_due = min(self._full_due, now + 900)
                self.error = str(exc)
            finally:
                self.step = None
                self.version += 1

    def _store(self, conn, items: list[dict]) -> list[str]:
        """Save track details and return their ids in order, without repeats."""
        tracks = {}
        for item in items:
            if track := parse_track(item):
                tracks.setdefault(track["video_id"], track)
        conn.executemany(
            "INSERT INTO yt_tracks (video_id, title, artists, album, duration, thumbnail, available, added) "
            "VALUES (:video_id, :title, :artists, :album, :duration, :thumbnail, :available, :added) "
            "ON CONFLICT(video_id) DO UPDATE SET title = excluded.title, artists = excluded.artists, "
            "album = COALESCE(excluded.album, album), duration = COALESCE(excluded.duration, duration), "
            "thumbnail = COALESCE(excluded.thumbnail, thumbnail), available = excluded.available",
            [{**self.db.encode(t), "added": time.time()} for t in tracks.values()])
        return list(tracks)

    def _replace_order(self, column: str, items: list[dict]) -> None:
        with self.db.batch() as conn:
            ids = self._store(conn, items)
            conn.execute(f"UPDATE yt_tracks SET {column} = NULL")
            conn.executemany(f"UPDATE yt_tracks SET {column} = ? WHERE video_id = ?", list(enumerate(ids)))

    def _sync_library(self, client) -> None:
        self._replace_order("library_order", client.get_library_songs(
            limit=EVERYTHING, order="recently_added"))

    def _sync_liked(self, client) -> None:
        self._replace_order("liked_order", client.get_liked_songs(limit=EVERYTHING)["tracks"])

    def _sync_playlists(self, client) -> None:
        found = [p for p in client.get_library_playlists(limit=None)
                 if p.get("playlistId") and p["playlistId"] not in SPECIAL_PLAYLISTS]
        failed = 0
        for position, entry in enumerate(found):
            if self._stop.is_set():
                return
            self.step = f"Reading playlist {position + 1} of {len(found)}"
            try:
                items = client.get_playlist(entry["playlistId"], limit=None)["tracks"]
            except requests.RequestException:
                raise
            except Exception:
                log.exception("Could not read playlist %s", entry["playlistId"])
                failed += 1
                continue
            with self.db.batch() as conn:
                ids = self._store(conn, items)
                conn.execute(
                    "INSERT INTO yt_playlists VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                    "title = excluded.title, position = excluded.position",
                    (entry["playlistId"], entry["title"], position))
                conn.execute("DELETE FROM yt_playlist_tracks WHERE playlist_id = ?", (entry["playlistId"],))
                conn.executemany("INSERT INTO yt_playlist_tracks VALUES (?, ?, ?)",
                                 [(entry["playlistId"], n, id_) for n, id_ in enumerate(ids)])
        keep = {p["playlistId"] for p in found}
        with self.db.batch() as conn:
            for row in conn.execute("SELECT id FROM yt_playlists").fetchall():
                if row["id"] not in keep:
                    conn.execute("DELETE FROM yt_playlists WHERE id = ?", (row["id"],))
                    conn.execute("DELETE FROM yt_playlist_tracks WHERE playlist_id = ?", (row["id"],))
        if failed:
            raise RuntimeError(f"{failed} playlists could not be read")

    def _sync_history(self, client) -> None:
        items = client.get_history()
        self._replace_order("recent_order", items)
        today = date.today()
        days = {"today": today.isoformat(), "yesterday": (today - timedelta(days=1)).isoformat()}
        with self.db.batch() as conn:
            for item in items:
                if not parse_track(item):
                    continue
                day = days.get(str(item.get("played", "")).lower())
                if day:
                    conn.execute("INSERT OR IGNORE INTO yt_plays VALUES (?, ?)", (item["videoId"], day))
                else:
                    # Older entries have no exact date, so they count once and only if new to us.
                    conn.execute(
                        "INSERT INTO yt_plays SELECT ?1, '' WHERE NOT EXISTS "
                        "(SELECT 1 FROM yt_plays WHERE video_id = ?1)", (item["videoId"],))

    def _remove_unused(self) -> None:
        self.db.execute(
            "DELETE FROM yt_tracks WHERE library_order IS NULL AND liked_order IS NULL "
            "AND recent_order IS NULL AND mark IS NULL "
            "AND video_id NOT IN (SELECT video_id FROM yt_playlist_tracks) "
            "AND video_id NOT IN (SELECT video_id FROM yt_plays)")

    # comparison

    def match(self) -> None:
        index = LocalIndex(self.library.tracks())
        results = [
            (*index.find(track), track["video_id"])
            for track in self.db.query("SELECT video_id, title, artists, duration FROM yt_tracks")
        ]
        with self.db.batch() as conn:
            conn.executemany("UPDATE yt_tracks SET status = ?, local_id = ? WHERE video_id = ?", results)
        self.version += 1
        self.on_match()

    def mark(self, video_id: str, mark: str | None) -> bool:
        cursor = self.db.execute("UPDATE yt_tracks SET mark = ? WHERE video_id = ?", (mark, video_id))
        self.version += 1
        self.on_match()
        return cursor.rowcount == 1

    # reading

    def status(self) -> dict:
        saved = "(library_order IS NOT NULL OR liked_order IS NOT NULL OR " \
                "video_id IN (SELECT video_id FROM yt_playlist_tracks))"
        counts = {"offline": 0, "possible": 0, "missing": 0}
        for row in self.db.query(
                f"SELECT COALESCE(mark, status) AS s, COUNT(*) AS n FROM yt_tracks WHERE {saved} GROUP BY s"):
            counts[row["s"]] = row["n"]
        sizes = self.db.query(
            "SELECT COUNT(library_order) AS library, COUNT(liked_order) AS liked, "
            "COUNT(recent_order) AS recent FROM yt_tracks")[0]
        return {
            "connected": self._session is not None,
            "account": self.account,
            "can_sign_in": self.shell is not None,
            "connecting": self.connecting,
            "step": self.step,
            "error": self.error,
            "last_sync": self.db.settings().get("youtube_synced"),
            "version": self.version,
            "counts": counts,
            "sizes": sizes,
            "playlists": self.db.query(
                "SELECT p.id, p.title, COUNT(t.video_id) AS tracks, "
                "COALESCE(SUM(COALESCE(y.mark, y.status) = 'offline'), 0) AS offline "
                "FROM yt_playlists p LEFT JOIN yt_playlist_tracks t ON t.playlist_id = p.id "
                "LEFT JOIN yt_tracks y ON y.video_id = t.video_id GROUP BY p.id ORDER BY p.position"),
        }

    def tracks(self, view: str) -> list[dict]:
        source, args = {
            "library": ("yt_tracks y WHERE y.library_order IS NOT NULL ORDER BY y.library_order", ()),
            "liked": ("yt_tracks y WHERE y.liked_order IS NOT NULL ORDER BY y.liked_order", ()),
            "recent": ("yt_tracks y WHERE y.recent_order IS NOT NULL ORDER BY y.recent_order", ()),
        }.get(view, (
            "yt_playlist_tracks t JOIN yt_tracks y ON y.video_id = t.video_id "
            "WHERE t.playlist_id = ? ORDER BY t.position", (view,)))
        rows = self.db.query(
            "SELECT y.video_id, y.title, y.artists, y.album, y.duration, y.thumbnail, y.available, "
            "y.mark, y.local_id, COALESCE(y.mark, y.status) AS status, "
            "(SELECT COUNT(*) FROM yt_plays p WHERE p.video_id = y.video_id) AS plays "
            f"FROM {source}", args)
        for row in rows:
            row["available"] = bool(row["available"])
        return rows
