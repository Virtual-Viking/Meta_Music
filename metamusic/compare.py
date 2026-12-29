"""Work out which YouTube Music tracks are already in the local library."""

import re
from collections import defaultdict

from .identify import VERSIONS, normalize, similarity

SAME_LENGTH = 7  # seconds; different masters of one recording vary by a few
CHANNEL = re.compile(r"\s*(?:-\s*topic|vevo|official)\s*$", re.I)
EXTRA = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]|\s+-\s+.*$")
MARKETING = re.compile(
    r"\s*[\(\[][^\)\]]*\b(?:video|visuali[sz]er|lyrics?|audio|from)\b[^\)\]]*[\)\]]|\s*\|.*$", re.I)


def _flat(text: str | None) -> str:
    """Normalised text that keeps featured artists."""
    return normalize(re.sub(r"\b(?:feat|ft|featuring)\b\.?", ",", text or "", flags=re.I))


def _versions(title: str) -> set[str]:
    return set(_flat(title).split()) & VERSIONS


def _base(title: str) -> str:
    """The song name without version notes, for finding other versions of it."""
    return normalize(EXTRA.sub("", title)) or normalize(title)


def _artist_score(names: list[str], local: str) -> float:
    best = 0.0
    for name in names:
        wanted = _flat(CHANNEL.sub("", name))
        if not wanted:
            continue
        if f" {wanted} " in f" {local} ":
            return 1.0
        joined, local_joined = wanted.replace(" ", ""), local.replace(" ", "")
        if len(joined) > 4 and joined == local_joined:
            return 1.0  # "TaylorSwift" from a channel name
        best = max(best, similarity(wanted, local))
    return best


def _readings(track: dict) -> list[tuple[str, list[str]]]:
    """Ways to read a title. Videos are often named "Artist - Song"."""
    title = MARKETING.sub("", track["title"]).strip() or track["title"]
    readings = [(title, track["artists"])]
    parts = re.split(r"\s+[-\u2013\u2014]\s+", title, maxsplit=1)
    if len(parts) == 2:
        readings.append((parts[1], [parts[0], *track["artists"]]))
    return readings


class LocalIndex:
    def __init__(self, tracks: list[dict]):
        self._tracks = {}
        self._words = defaultdict(set)
        for t in tracks:
            base = _base(t["title"])
            self._tracks[t["id"]] = {
                "title": normalize(t["title"]), "base": base, "versions": _versions(t["title"]),
                "artists": [_flat(t["artist"]), _flat(t["albumartist"])], "duration": t["duration"],
            }
            for word in set(base.split()):
                self._words[word].add(t["id"])

    def _candidates(self, base: str) -> set[int]:
        # The two rarest words are enough, and keep large libraries fast.
        known = sorted((self._words[w] for w in set(base.split()) if w in self._words), key=len)
        return set().union(*known[:2])

    def find(self, track: dict) -> tuple[str, int | None]:
        """Return ("offline" | "possible" | "missing", local track id)."""
        best = (0.0, "missing", None)
        for title, artists in _readings(track):
            base, full, versions = _base(title), normalize(title), _versions(title)
            for track_id in self._candidates(base):
                local = self._tracks[track_id]
                base_score = similarity(base, local["base"])
                if base_score < 0.85:
                    continue
                artist = max(_artist_score(artists, name) for name in local["artists"])
                if artist < 0.6:
                    continue
                gap = abs(track["duration"] - local["duration"]) if track["duration"] else None
                exact = (
                    versions == local["versions"] and artist >= 0.85
                    and (similarity(full, local["title"]) >= 0.92 or base_score >= 0.97)
                    and gap is not None and gap <= SAME_LENGTH)
                score = base_score + artist - min(gap if gap is not None else 30, 60) / 60
                if versions != local["versions"]:
                    score -= 0.5
                found = (score + (10 if exact else 0), "offline" if exact else "possible", track_id)
                best = max(best, found, key=lambda x: x[0])
                if best[2] is None:
                    best = found
        return best[1], best[2]
