"""Decide which recording a file is, and how sure we are."""

import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from . import tags
from .catalog import Catalog, FingerprintError, fingerprint

# A text search never proves which recording a file contains, so it stays below
# the default automatic threshold.
UNCERTAIN_CAP = 0.80
LOOKUPS = 4

NOISE = re.compile(
    r"[\(\[]\s*(?:official\s*(?:music\s*|lyrics?\s*)?(?:video|audio|visuali[sz]er)?|lyrics?(?:\s*video)?|"
    r"audio|hd|hq|4k|explicit|clean|(?:\d{4}\s*)?(?:digital(?:ly)?\s*)?remaster(?:ed)?(?:\s*\d{4})?"
    r"(?:\s*version)?)\s*[\)\]]", re.I)
REMASTER_SUFFIX = re.compile(r"\s+-\s+(?:\d{4}\s+)?(?:digital\s+)?remaster(?:ed)?(?:\s+\d{4})?\s*$", re.I)
FEATURING = re.compile(r"\s*[\(\[]?\b(?:feat|ft|featuring)\b\.?\s.*$", re.I)
GENERIC = re.compile(
    r"^(?:track|audio ?track|title|unknown|untitled|unknown (?:artist|album|title)|"
    r"various(?: artists)?|new recording)?[\s\d]*$", re.I)
VERSIONS = {
    "live", "remix", "acoustic", "instrumental", "karaoke", "demo", "cover",
    "unplugged", "reprise", "edit", "mix", "slowed", "sped",
}


def clean(text: str) -> str:
    return REMASTER_SUFFIX.sub("", NOISE.sub("", text)).strip()


def normalize(text: str | None) -> str:
    if not text:
        return ""
    text = FEATURING.sub("", clean(text)).casefold().replace("&", " and ")
    # Drop Latin accents only: combining marks carry meaning in scripts such as Devanagari.
    text = re.sub(r"[\u0300-\u036f]", "", unicodedata.normalize("NFKD", text))
    text = re.sub(r"['\u2019`]", "", text)
    text = "".join(" " if unicodedata.category(c)[0] in "PSZ" else c for c in text)
    return " ".join(unicodedata.normalize("NFC", text).split())


def similarity(a: str | None, b: str | None) -> float:
    a, b = normalize(a), normalize(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ordered = SequenceMatcher(None, a, b).ratio()
    shuffled = SequenceMatcher(None, " ".join(sorted(a.split())), " ".join(sorted(b.split()))).ratio()
    return max(ordered, shuffled)


def title_similarity(a: str, b: str) -> float:
    score = similarity(a, b)
    if (set(normalize(a).split()) & VERSIONS) != (set(normalize(b).split()) & VERSIONS):
        score *= 0.6
    return score


def duration_score(a: float | None, b: float | None) -> float | None:
    """1.0 within two seconds, falling to 0 at fifteen seconds apart."""
    if not a or not b:
        return None
    return max(0.0, min(1.0, 1 - (abs(a - b) - 2) / 13))


def _useful(text) -> str | None:
    text = clean(str(text)) if text else ""
    return None if GENERIC.match(text) else text


def build_hints(path: Path, inbox: Path | None, existing: dict) -> dict:
    """Combine tags, filename and folder names. All of it is treated as a clue, not a fact."""
    stem = path.stem.replace("_", " ").strip()
    track = None
    # "01 - Song" or "01. Song", but not "99 Problems".
    if m := re.match(r"^(\d{1,3})\s*[-.)]\s*(?=\S)", stem) or re.match(r"^(0\d)\s+(?=\S)", stem):
        track, stem = int(m.group(1)), stem[m.end():]
    parts = re.split(r"\s+-\s+", clean(stem), maxsplit=1)
    file_artist, file_title = (parts[0], parts[1]) if len(parts) == 2 else (None, parts[0])
    folder = path.parent.name if inbox is None or path.parent != inbox else None
    if folder:
        folder = re.sub(r"\s*[\(\[]\d{4}[\)\]]\s*|^\d{4}\s+-\s+", "", folder)
    return {
        "title": _useful(existing.get("title")) or _useful(file_title),
        "artist": _useful(existing.get("artist")) or _useful(file_artist),
        "album": _useful(existing.get("album")) or _useful(folder),
        "track": existing.get("track") or track,
    }


def _credit(entity: dict) -> str:
    return "".join(c["name"] + c.get("joinphrase", "") for c in entity.get("artist-credit", []))


def _release_rank(release: dict, hints: dict) -> tuple:
    group = release.get("release-group") or {}
    secondary = group.get("secondary-types") or []
    album = similarity(hints.get("album"), release.get("title")) if hints.get("album") else 0
    track = next((t for m in release.get("media", []) for t in m.get("tracks", [])), {})
    return (
        album if album >= 0.75 else 0,
        release.get("status") == "Official",
        not secondary,
        {"Album": 2, "EP": 1, "Single": 1}.get(group.get("primary-type"), 0),
        bool(hints.get("track")) and track.get("position") == hints.get("track"),
        # Prefer the earliest release, with undated ones last.
        tuple(-ord(c) for c in (release.get("date") or "9999").ljust(10, "-")),
    )


def build_metadata(recording: dict, hints: dict) -> dict:
    releases = recording.get("releases") or []
    release = max(releases, key=lambda r: _release_rank(r, hints)) if releases else {}
    group = release.get("release-group") or {}
    medium = next((m for m in release.get("media", []) if m.get("tracks")), {})
    track = (medium.get("tracks") or [{}])[0]
    genres = sorted(recording.get("genres") or [], key=lambda g: -g.get("count", 0))
    artist = _credit(recording)
    return {
        "title": recording["title"],
        "artist": artist,
        "album": release.get("title"),
        "albumartist": _credit(release) or artist,
        "date": release.get("date") or recording.get("first-release-date") or None,
        "track": track.get("position"),
        "track_total": medium.get("track-count"),
        "disc": medium.get("position"),
        "disc_total": len(release.get("media", [])) or None,
        "genre": genres[0]["name"].title() if genres else None,
        "isrc": (recording.get("isrcs") or [None])[0],
        "duration": recording["length"] / 1000 if recording.get("length") else None,
        "mb_recording": recording["id"],
        "mb_album": release.get("id"),
        "mb_releasegroup": group.get("id"),
    }


def score(meta: dict, hints: dict, duration: float, print_score: float | None) -> tuple[float, dict]:
    """Combine the available evidence into one confidence value between 0 and 1."""
    length = duration_score(duration, meta.get("duration"))
    evidence = {
        "fingerprint": print_score,
        "duration": length,
        "title": title_similarity(hints["title"], meta["title"]) if hints.get("title") else None,
        "artist": similarity(hints["artist"], meta["artist"]) if hints.get("artist") else None,
        "album": similarity(hints["album"], meta["album"])
        if hints.get("album") and meta.get("album") else None,
    }
    if print_score is not None:
        weights = {"fingerprint": 0.65, "duration": 0.15, "title": 0.12, "artist": 0.08}
        evidence["album"] = None  # recordings appear on many albums, so this proves nothing
    else:
        weights = {"duration": 0.25, "title": 0.35, "artist": 0.30, "album": 0.10}
    values = {k: v for k, v in evidence.items() if v is not None}
    if print_score is None and length is None:
        values["duration"] = 0.5  # an unknown length must not beat a confirmed one
    known = {k: w for k, w in weights.items() if k in values}
    total = sum(values[k] * w for k, w in known.items()) / sum(known.values()) if known else 0.0
    if print_score is None:
        # Scaled, not clamped, so better matches still rank above worse ones.
        # Without both names to compare, a text match says very little.
        total *= UNCERTAIN_CAP if hints.get("title") and hints.get("artist") else 0.5
    elif length is None:
        total = min(total, 0.9)
    return round(total, 3), {k: round(v, 3) for k, v in evidence.items() if v is not None}


def _candidate(recording, hints, duration, print_score=None, sources=0) -> dict:
    meta = build_metadata(recording, hints)
    confidence, evidence = score(meta, hints, duration, print_score)
    # Between equal matches, prefer the one released on a proper album.
    best_release = max((_release_rank(r, hints)[:4] for r in recording.get("releases") or []),
                       default=(0, False, False, 0))
    return {
        "meta": meta, "confidence": confidence, "evidence": evidence, "sources": sources,
        "method": "text" if print_score is None else "fingerprint",
        "tiebreak": [float(x) for x in best_release],
    }


def _order(c: dict) -> tuple:
    return c["confidence"], c["sources"], c.get("tiebreak", [])


def rank(candidates: list[dict]) -> list[dict]:
    """Sort best first, and hold back a winner that has a credible, different rival."""
    unique: dict[str, dict] = {}
    for c in candidates:
        key = c["meta"]["mb_recording"]
        if key not in unique or unique[key]["confidence"] < c["confidence"]:
            unique[key] = c
    ranked = sorted(unique.values(), key=_order, reverse=True)
    if ranked:
        top = ranked[0]
        for other in ranked[1:]:
            different = (
                title_similarity(top["meta"]["title"], other["meta"]["title"]) < 0.85
                or similarity(top["meta"]["artist"], other["meta"]["artist"]) < 0.7)
            credible = other["sources"] >= top["sources"] * 0.1
            if different and credible and top["confidence"] - other["confidence"] < 0.03:
                top["confidence"] = min(top["confidence"], UNCERTAIN_CAP)
                top["ambiguous"] = True
                break
    return ranked


def search_text(catalog: Catalog, title: str, artist: str | None, hints: dict,
                duration: float) -> list[dict]:
    found = [
        _candidate(r, hints, duration)
        for r in catalog.search(title, artist)
    ]
    found.sort(key=_order, reverse=True)
    out = []
    for c in found[:LOOKUPS]:
        full = catalog.recording(c["meta"]["mb_recording"])
        out.append(_candidate(full, hints, duration) if full else c)
    return out


def identify(path: Path, inbox: Path | None, key: str, catalog: Catalog) -> dict:
    info = tags.read(path)
    duration = info["duration"]
    hints = build_hints(path, inbox, info["tags"])
    candidates: list[dict] = []
    note = None

    if key:
        try:
            matches = catalog.acoustid(key, fingerprint(path), duration)
        except FingerprintError as exc:
            matches, note = [], str(exc)

        def early_rank(m: dict) -> tuple:
            rough = {"title": m["title"], "artist": m["artist"] or "", "duration": m["duration"]}
            guess = score(rough, hints, duration, m["fingerprint"])[0] if m["title"] else 0
            return guess, m["sources"]

        for m in sorted(matches, key=early_rank, reverse=True)[:LOOKUPS]:
            full = catalog.recording(m["id"])
            if full:
                candidates.append(_candidate(
                    full, hints, duration, m["fingerprint"], m["sources"]))

    if hints["title"] and max((c["confidence"] for c in candidates), default=0) < 0.6:
        candidates += search_text(catalog, hints["title"], hints["artist"], hints, duration)

    return {"info": info, "hints": hints, "candidates": rank(candidates), "note": note}
