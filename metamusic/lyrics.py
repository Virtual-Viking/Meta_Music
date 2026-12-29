"""Lyrics from LRCLIB, a free community database. Looked up only when asked for."""

import re
import time

import httpx

from . import USER_AGENT
from .catalog import TemporaryError
from .compare import same_song
from .db import Database

API = "https://lrclib.net/api"
LINE = re.compile(r"\[(\d+):(\d+(?:[.:]\d+)?)\]")
NOT_FOUND_FOR = 7 * 86400
SAME_LENGTH = 3
JOINED = re.compile(r"\s+(?:feat\.?|ft\.?|featuring|with|x|&|and)\s+|\s*[,;/]\s*", re.I)


def parse(text: str) -> list[dict]:
    """Timed lines from LRC text. One line may carry several times."""
    lines = []
    for row in text.splitlines():
        stamps = LINE.findall(row)
        words = LINE.sub("", row).strip()
        lines += [{"time": int(m) * 60 + float(s.replace(":", ".")), "text": words} for m, s in stamps]
    return sorted(lines, key=lambda line: line["time"])


class Lyrics:
    def __init__(self, db: Database, transport: httpx.BaseTransport | None = None):
        self.db = db
        self._http = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=20, transport=transport)

    def close(self) -> None:
        self._http.close()

    def _get(self, path: str, **params):
        try:
            response = self._http.get(f"{API}/{path}", params={k: v for k, v in params.items() if v})
        except httpx.HTTPError as exc:
            raise TemporaryError("The lyrics service could not be reached") from exc
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise TemporaryError("The lyrics service is busy")
        try:
            return response.json()
        except ValueError as exc:
            raise TemporaryError("The lyrics service sent an unreadable reply") from exc

    def _look_up(self, track: dict) -> dict | None:
        found = self._get("get", track_name=track["title"], artist_name=track["artist"],
                          album_name=track["album"], duration=round(track["duration"]))
        if found and (found.get("syncedLyrics") or found.get("instrumental")):
            return found
        # Artists are often credited differently, so try the first name alone.
        options = self._get("search", track_name=track["title"], artist_name=JOINED.split(track["artist"])[0]) or []
        close = [o for o in options if abs((o.get("duration") or 0) - track["duration"]) <= SAME_LENGTH
                 and same_song(o.get("trackName") or "", track["title"])
                 and (o.get("syncedLyrics") or o.get("plainLyrics"))]
        close.sort(key=lambda o: (not o.get("syncedLyrics"), abs(o["duration"] - track["duration"])))
        if close and (close[0].get("syncedLyrics") or not found):
            return close[0]
        return found

    def get(self, track_id: int) -> dict | None:
        """Lyrics for a library track, or None if there is no such track."""
        rows = self.db.query("SELECT title, artist, album, duration FROM tracks WHERE id = ?", (track_id,))
        if not rows:
            return None
        track = rows[0]
        key = f"{track['title']}\n{track['artist']}\n{round(track['duration'])}"
        saved = self.db.query("SELECT * FROM lyrics WHERE key = ?", (key,))
        if not saved or (not saved[0]["found"] and saved[0]["fetched"] < time.time() - NOT_FOUND_FOR):
            found = self._look_up(track)
            self.db.execute("INSERT OR REPLACE INTO lyrics VALUES (?, ?, ?, ?, ?, ?)", (
                key, found is not None, (found or {}).get("syncedLyrics"), (found or {}).get("plainLyrics"),
                bool((found or {}).get("instrumental")), time.time()))
            saved = self.db.query("SELECT * FROM lyrics WHERE key = ?", (key,))
        row = saved[0]
        return {"lines": parse(row["synced"] or ""), "plain": row["plain"], "instrumental": bool(row["instrumental"])}
