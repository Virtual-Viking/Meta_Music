"""Work out which YouTube Music tracks are already in the local library."""

import re
from collections import defaultdict

from .identify import VERSIONS, normalize, similarity

SAME_LENGTH = 7  # seconds; different masters of one recording vary by a few
CHANNEL = re.compile(r"\s*(?:-\s*topic|vevo|official)\s*$", re.I)
BRACKETS = re.compile(r"\s*[\(\[][^\(\)\[\]]*[\)\]]")
SUFFIX = re.compile(r"\s+-\s+.*$")
FEATURED = re.compile(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\b[^\(\)\[\]]*[\)\]]", re.I)
# Notes that do not make it a different recording.
HARMLESS = {
    "album", "audio", "bonus", "clean", "deluxe", "explicit", "from", "hd", "hq", "lyric", "lyrics", "music",
    "official", "original", "remaster", "remastered", "single", "stereo", "the", "track", "version", "video",
}
MARKETING = re.compile(
    r"\s*[\(\[][^\)\]]*\b(?:video|visuali[sz]er|lyrics?|audio|from)\b[^\)\]]*[\)\]]|\s*\|.*$", re.I)


def _flat(text: str | None) -> str:
    """Normalised text that keeps featured artists."""
    return normalize(re.sub(r"\b(?:feat|ft|featuring)\b\.?", ",", text or "", flags=re.I))


def _versions(title: str) -> set[str]:
    return set(_flat(title).split()) & VERSIONS


def _base(title: str) -> str:
    """The song name without version notes, for finding other versions of it."""
    text, count = title, 1
    while count:  # innermost first, for notes such as "((Remix) Bonus Track)"
        text, count = BRACKETS.subn("", text)
    return normalize(SUFFIX.sub("", text)) or normalize(title)


def _without_marketing(title: str) -> str:
    """Drop "(Official Video)" but keep "(Live from Paris)"."""
    return MARKETING.sub(lambda m: m[0] if _versions(m[0]) else "", title).strip() or title


def _notes(title: str) -> set[str]:
    """Words that say which recording this is, such as "remix" or "reignited"."""
    words = normalize(FEATURED.sub("", _without_marketing(title))).split()
    return {w for w in words if not re.fullmatch(r"(?:19|20)\d\d", w)} - set(_base(title).split()) - HARMLESS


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
    title = _without_marketing(track["title"])
    readings = [(title, track["artists"])]
    parts = re.split(r"\s+[-\u2013\u2014]\s+", title, maxsplit=1)
    if len(parts) == 2:
        readings.append((parts[1], [parts[0], *track["artists"]]))
    return readings


def song_key(track: dict) -> str:
    """The same for every copy of one recording, such as the video and the album track."""
    title, artists = _readings(track)[-1]
    # "Artist - Song" only counts as such when the artist is confirmed by the channel.
    if title != _without_marketing(track["title"]) and _artist_score(
            [artists[0]], _flat(CHANNEL.sub("", " ".join(artists[1:])))) < 0.85:
        title, artists = track["title"], track["artists"]
    artist = _flat(CHANNEL.sub("", artists[0])).replace(" ", "") if artists else ""
    return "|".join((_base(title), " ".join(sorted(_notes(title) | _versions(title))), artist))


def same_song(a: str, b: str, loose: bool = False) -> bool:
    """Compare two titles from the same album."""
    if loose:
        return similarity(_base(a), _base(b)) >= 0.6
    return similarity(_base(a), _base(b)) >= 0.9 and _notes(a) == _notes(b) and _versions(a) == _versions(b)


class LocalIndex:
    def __init__(self, tracks: list[dict]):
        self._tracks = {}
        self._words = defaultdict(set)
        for t in tracks:
            base = _base(t["title"])
            self._tracks[t["id"]] = {
                "title": normalize(t["title"]), "base": base, "versions": _versions(t["title"]),
                "notes": _notes(t["title"]),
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
            base, full = _base(title), normalize(title)
            versions, notes = _versions(title), _notes(title)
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
                    versions == local["versions"] and notes == local["notes"] and artist >= 0.85
                    and (similarity(full, local["title"]) >= 0.92 or base_score >= 0.97)
                    and gap is not None and gap <= SAME_LENGTH)
                score = base_score + artist - min(gap if gap is not None else 30, 60) / 60
                if versions != local["versions"]:
                    score -= 0.5
                elif notes != local["notes"]:
                    score -= 0.25
                found = (score + (10 if exact else 0), "offline" if exact else "possible", track_id)
                best = max(best, found, key=lambda x: x[0])
                if best[2] is None:
                    best = found
        return best[1], best[2]
