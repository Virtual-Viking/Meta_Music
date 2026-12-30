"""What to buy next, which albums are incomplete, and playlists made of local files."""

import json
import logging
import os
import threading
import time
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from .catalog import Catalog, TemporaryError
from .compare import LocalIndex, song_key, same_song
from .db import Database
from .exporter import safe_name
from .library import Library, art_size
from .youtube import YouTubeMusic

log = logging.getLogger("metamusic")
PLAYLIST_FOLDER = "Playlists"
NOT_AUDIO = ("DVD", "Blu-ray", "VHS")
RETRY = 900


def release_tracks(release: dict) -> list[dict]:
    """The audio tracks of a MusicBrainz release."""
    out = []
    for medium in release.get("media", []):
        # "DVD-Audio" is music; other DVDs are films.
        kind = medium.get("format") or ""
        if any(word in kind for word in NOT_AUDIO) and "Audio" not in kind:
            continue
        for track in medium.get("tracks", []):
            recording = track.get("recording") or {}
            if recording.get("video"):
                continue
            credit = track.get("artist-credit") or recording.get("artist-credit") or []
            length = track.get("length") or recording.get("length")
            out.append({
                "disc": medium.get("position"), "track": track.get("position"), "title": track["title"],
                "artist": "".join(c["name"] + c.get("joinphrase", "") for c in credit),
                "duration": length / 1000 if length else None,
            })
    return out


class Collection:
    def __init__(self, db: Database, library: Library, catalog: Catalog, youtube: YouTubeMusic):
        self.db = db
        self.library = library
        self.catalog = catalog
        self.checking = False
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._files_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        # Runs after every comparison, which also follows each change to the library.
        youtube.on_match = self._changed

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="collection", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _changed(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self.write_playlists()
                self.fetch_albums()
                self.fetch_artwork()
            except Exception:
                log.exception("Collection step failed")
            self._wake.wait(RETRY)

    # buy list

    def buy_list(self) -> dict:
        month = (date.today() - timedelta(days=30)).isoformat()
        rows = self.db.query(
            "SELECT y.*, COALESCE(y.mark, y.status) AS state, "
            "(SELECT COUNT(*) FROM yt_plays p WHERE p.video_id = y.video_id) AS plays, "
            "(SELECT COUNT(*) FROM yt_plays p WHERE p.video_id = y.video_id AND p.day >= ?) AS lately, "
            "(SELECT COUNT(*) FROM yt_playlist_tracks t WHERE t.video_id = y.video_id) AS playlists "
            "FROM yt_tracks y", (month,))
        hidden = {r["key"] for r in self.db.query("SELECT key FROM buy_hidden")}
        # The same song is often saved twice, as a video and as an album track.
        songs = defaultdict(list)
        for row in rows:
            songs[song_key(row)].append(row)
        wanted, skipped = [], []
        for key, group in songs.items():
            if any(r["state"] != "missing" for r in group):
                continue
            best = max(group, key=lambda r: (bool(r["album"]), r["available"], r["plays"]))
            plays, lately = max(r["plays"] for r in group), max(r["lately"] for r in group)
            playlists = max(r["playlists"] for r in group)
            liked = any(r["liked_order"] is not None for r in group)
            saved = any(r["library_order"] is not None for r in group)
            recent = min((r["recent_order"] for r in group if r["recent_order"] is not None), default=None)
            score = (3 * plays + 2 * lately + 4 * liked + 2 * saved + 2 * min(playlists, 3)
                     + (2 * (1 - recent / 200) if recent is not None and recent < 200 else 0))
            item = {
                "key": key, "video_id": best["video_id"], "title": best["title"], "artists": best["artists"],
                "album": best["album"], "duration": best["duration"], "thumbnail": best["thumbnail"],
                "plays": plays, "liked": liked, "saved": saved, "playlists": playlists,
                "score": round(score, 2),
            }
            (skipped if key in hidden else wanted).append(item)
        wanted.sort(key=lambda i: (-i["score"], i["title"].casefold()))
        possible = sum(r["state"] == "possible" for r in rows)
        return {"items": wanted, "hidden": skipped, "possible": possible}

    def hide(self, key: str, hidden: bool) -> None:
        if hidden:
            self.db.execute("INSERT OR IGNORE INTO buy_hidden VALUES (?)", (key,))
        else:
            self.db.execute("DELETE FROM buy_hidden WHERE key = ?", (key,))

    # albums

    def fetch_albums(self) -> None:
        """Look up the full track list of each album once."""
        wanted = self.db.query(
            "SELECT DISTINCT mb_album AS id FROM tracks WHERE mb_album IS NOT NULL "
            "AND mb_album NOT IN (SELECT id FROM releases)")
        self.checking = bool(wanted)
        try:
            for row in wanted:
                if self._stop.is_set():
                    return
                release = self.catalog.release(row["id"])
                found = release_tracks(release) if release else []
                self.db.execute("INSERT OR REPLACE INTO releases VALUES (?, ?, ?)",
                                (row["id"], json.dumps(found, ensure_ascii=False), time.time()))
        except TemporaryError as exc:
            log.warning("Album check paused: %s", exc)
        finally:
            self.checking = False

    def fetch_artwork(self) -> None:
        """Download high-resolution artwork once per album, for large screens."""
        if not self.db.settings()["large_artwork"]:
            return
        for row in self.db.query(
                "SELECT mb_album AS id, MAX(COALESCE(art_size, 0)) AS size FROM tracks WHERE mb_album IS NOT NULL "
                "AND mb_album NOT IN (SELECT id FROM large_art) GROUP BY mb_album"):
            if self._stop.is_set():
                return
            try:
                data = self.catalog.original_cover(row["id"])
            except TemporaryError as exc:
                log.warning("Artwork download paused: %s", exc)
                return
            saved = bool(data) and art_size(data) > row["size"] and self.library.save_large_art(row["id"], data)
            self.db.execute("INSERT OR REPLACE INTO large_art VALUES (?, ?)", (row["id"], saved))

    def albums(self) -> dict:
        local = self.library.tracks()
        index = LocalIndex(local)
        groups = defaultdict(list)
        for track in local:
            if track["mb_album"]:
                groups[track["mb_album"]].append(track)
        known = {r["id"]: json.loads(r["tracks"]) for r in self.db.query("SELECT id, tracks FROM releases")}
        out = []
        for id_, owned in groups.items():
            listing = known.get(id_)
            if not listing:
                continue
            missing = []
            for track in listing:
                in_album = any(
                    same_song(track["title"], t["title"])
                    or ((t["disc"] or 1, t["track"]) == (track["disc"], track["track"])
                        and same_song(track["title"], t["title"], loose=True))
                    for t in owned)
                # A track bought as a single still counts.
                if not in_album and index.find({**track, "artists": [track["artist"]]})[0] != "offline":
                    missing.append(track)
            first = owned[0]
            out.append({
                "id": id_, "title": first["album"], "artist": first["albumartist"], "date": first["date"],
                "cover": first["id"], "total": len(listing), "missing": missing,
            })
        out.sort(key=lambda a: (not a["missing"], len(a["missing"]) / a["total"], a["title"].casefold()))
        unknown = sum(not t["mb_album"] for t in local)
        return {"albums": out, "checking": self.checking, "unknown": unknown}

    # playlists

    def playlists(self) -> list[dict]:
        rows = self.db.query(
            "SELECT p.id, p.title, COALESCE(y.mark, y.status) AS state, l.id AS track "
            "FROM yt_playlists p LEFT JOIN yt_playlist_tracks t ON t.playlist_id = p.id "
            "LEFT JOIN yt_tracks y ON y.video_id = t.video_id LEFT JOIN tracks l ON l.id = y.local_id "
            "ORDER BY p.position, t.position")
        out: dict[str, dict] = {}
        for row in rows:
            entry = out.setdefault(row["id"], {"id": row["id"], "title": row["title"], "total": 0, "tracks": []})
            entry["total"] += row["state"] is not None
            if row["state"] == "offline" and row["track"] is not None:
                entry["tracks"].append(row["track"])
        return list(out.values())

    def write_playlists(self) -> None:
        """Keep .m3u8 files in the export folder up to date, if the user asked for them."""
        with self._files_lock:
            settings = self.db.settings()
            root = Path(settings["export"]) if settings["export"] else None
            if not root or not root.is_dir():
                return
            folder, ours = root / PLAYLIST_FOLDER, set(settings.get("playlist_manifest") or [])
            files: dict[str, str] = {}
            if settings["playlist_files"]:
                tracks = {t["id"]: t for t in self.db.query("SELECT id, path, title, artist, duration FROM tracks")}
                for playlist in self.playlists():
                    owned = [tracks[i] for i in playlist["tracks"] if i in tracks]
                    if not owned:
                        continue
                    stem, n = safe_name(playlist["title"]) or "Playlist", 1
                    name = f"{stem}.m3u8"
                    # Never replace a playlist file that this app did not make.
                    while name in files or (name not in ours and (folder / name).exists()):
                        n += 1
                        name = f"{stem} ({n}).m3u8"
                    lines = ["#EXTM3U"]
                    for t in owned:
                        path = Path(os.path.relpath(t["path"], folder)).as_posix()
                        lines += [f"#EXTINF:{round(t['duration'])},{t['artist']} - {t['title']}", path]
                    files[name] = "\n".join(lines) + "\n"
            if files:
                folder.mkdir(exist_ok=True)
            # Recorded first, so that an interruption cannot leave files we no longer recognise.
            if ours | files.keys() != ours:
                self.db.save_settings({"playlist_manifest": sorted(ours | files.keys())})
            for name, text in files.items():
                path = folder / name
                if not path.is_file() or path.read_text(encoding="utf-8") != text:
                    path.write_text(text, encoding="utf-8", newline="\n")
            for name in ours - files.keys():
                (folder / name).unlink(missing_ok=True)
            if ours != files.keys():
                self.db.save_settings({"playlist_manifest": sorted(files)})
            if not files and folder.is_dir() and ours and not any(folder.iterdir()):
                folder.rmdir()
