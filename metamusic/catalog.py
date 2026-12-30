"""Clients for fingerprinting, AcoustID, MusicBrainz and the Cover Art Archive."""

import shutil
import subprocess
import threading
import time
from pathlib import Path

import httpx

from . import USER_AGENT

MAX_ORIGINAL = 40 * 1024 * 1024
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class TemporaryError(Exception):
    """Network trouble or a busy service; worth trying again later."""


class SetupError(Exception):
    """Something the user has to fix before any job can succeed."""


class FingerprintError(Exception):
    pass


def fingerprint(path: Path) -> str:
    """Chromaprint fingerprint of the first two minutes, as AcoustID expects."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SetupError("FFmpeg was not found. Install it and make sure it is on your PATH.")
    try:
        result = subprocess.run(
            [ffmpeg, "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", "-t", "120",
             "-f", "chromaprint", "-fp_format", "base64", "-"],
            capture_output=True, timeout=120, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise FingerprintError("Fingerprinting took too long") from exc
    value = result.stdout.decode("ascii", "ignore").strip()
    if result.returncode or not value:
        detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise FingerprintError(detail[-1] if detail else "FFmpeg produced no fingerprint")
    return value


class Throttle:
    def __init__(self, interval: float):
        self._interval = interval
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            delay = self._next - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self._next = time.monotonic() + self._interval


class Catalog:
    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._http = httpx.Client(
            headers={"User-Agent": USER_AGENT}, timeout=20, follow_redirects=True,
            transport=transport)
        self._acoustid = Throttle(0.35)  # limit is 3 requests per second
        self._musicbrainz = Throttle(1.1)  # limit is 1 request per second
        self.retry_wait = 1.0
        self._recordings: dict[str, dict] = {}

    def close(self) -> None:
        self._http.close()

    def _send(self, method: str, url: str, throttle: Throttle | None = None, tries: int = 3,
              **kwargs) -> httpx.Response:
        """Send a request, retrying briefly because busy services reject calls at random."""
        for attempt in range(1, tries + 1):
            if throttle:
                throttle.wait()
            wait = self.retry_wait * min(attempt, 4)
            try:
                response = self._http.request(method, url, **kwargs)
            except httpx.HTTPError as exc:
                error = TemporaryError(f"Could not reach {httpx.URL(url).host}")
                error.__cause__ = exc
            else:
                if response.status_code not in (429, 500, 502, 503, 504):
                    return response
                error = TemporaryError(f"{response.url.host} is busy (HTTP {response.status_code})")
                asked = response.headers.get("retry-after", "")
                if asked.isdigit():
                    if int(asked) > 30:
                        raise error
                    wait = max(wait, int(asked))
            if attempt < tries:
                time.sleep(wait)
        raise error

    def acoustid(self, key: str, print_: str, duration: float) -> list[dict]:
        response = self._send("POST", "https://api.acoustid.org/v2/lookup", self._acoustid, data={
            "client": key, "format": "json", "duration": str(int(duration)),
            "fingerprint": print_, "meta": "recordings sources"})
        try:
            data = response.json()
        except ValueError as exc:
            raise TemporaryError("AcoustID sent an unreadable reply") from exc
        if data.get("status") != "ok":
            error = data.get("error", {})
            if error.get("code") == 4:
                raise SetupError("AcoustID rejected your API key. Check it in Settings.")
            raise FingerprintError(f"AcoustID: {error.get('message', 'unknown error')}")
        best: dict[str, dict] = {}
        for result in data.get("results", []):
            for rec in result.get("recordings", []):
                item = {
                    "id": rec["id"],
                    "fingerprint": float(result.get("score", 0)),
                    "sources": rec.get("sources", 1),
                    "title": rec.get("title"),
                    "artist": "".join(
                        a["name"] + a.get("joinphrase", "") for a in rec.get("artists", [])) or None,
                    "duration": rec.get("duration"),
                }
                if rec["id"] not in best or best[rec["id"]]["fingerprint"] < item["fingerprint"]:
                    best[rec["id"]] = item
        return list(best.values())

    def _mb(self, path: str, **params) -> dict | None:
        response = self._send(
            "GET", f"https://musicbrainz.org/ws/2/{path}", self._musicbrainz, tries=8,
            params={**params, "fmt": "json"})
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise TemporaryError(f"MusicBrainz returned HTTP {response.status_code}")
        return response.json()

    def recording(self, recording_id: str) -> dict | None:
        # Remembered so that retrying a file does not repeat lookups that already worked.
        if recording_id not in self._recordings:
            found = self._mb(
                f"recording/{recording_id}",
                inc="artist-credits releases release-groups media isrcs genres")
            if found is None:
                return None
            if len(self._recordings) >= 500:
                self._recordings.pop(next(iter(self._recordings)))
            self._recordings[recording_id] = found
        return self._recordings[recording_id]

    def release(self, release_id: str) -> dict | None:
        return self._mb(f"release/{release_id}", inc="recordings artist-credits")

    def search(self, title: str, artist: str | None) -> list[dict]:
        def quoted(text: str) -> str:
            return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'

        query = f"recording:{quoted(title)}"
        if artist:
            query += f" AND artist:{quoted(artist)}"
        # Popular songs have dozens of recordings, so take the largest page allowed.
        data = self._mb("recording", query=query, limit=100)
        return (data or {}).get("recordings", [])

    def original_cover(self, release_id: str) -> bytes | None:
        """The artwork exactly as uploaded, often 3000 pixels wide. Kept to a sensible download."""
        try:
            with self._http.stream("GET", f"https://coverartarchive.org/release/{release_id}/front") as response:
                if response.status_code == 404:
                    return None
                if response.status_code != 200:
                    raise TemporaryError(f"The artwork service returned HTTP {response.status_code}")
                data = bytearray()
                for chunk in response.iter_bytes():
                    data += chunk
                    if len(data) > MAX_ORIGINAL:
                        return None
                return bytes(data)
        except httpx.HTTPError as exc:
            raise TemporaryError("Could not reach the artwork service") from exc

    def cover(self, release_id: str | None, group_id: str | None) -> tuple[bytes, str] | None:
        for kind, id_ in (("release", release_id), ("release-group", group_id)):
            if not id_:
                continue
            for size in (1200, 500):
                try:
                    response = self._send("GET", f"https://coverartarchive.org/{kind}/{id_}/front-{size}")
                except TemporaryError:
                    continue  # missing artwork should never block an export
                mime = response.headers.get("content-type", "").split(";")[0]
                if response.status_code == 200 and mime in ("image/jpeg", "image/png"):
                    return response.content, mime
        return None
