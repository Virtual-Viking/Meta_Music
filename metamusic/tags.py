"""Read and write tags across audio formats using one common set of field names."""

import base64
from pathlib import Path

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TPOS, TRCK, TSRC, TXXX, UFID,
)
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm

EXTENSIONS = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav", ".aiff", ".aif"}

ID3_FRAMES = {
    "title": TIT2, "artist": TPE1, "album": TALB, "albumartist": TPE2,
    "date": TDRC, "genre": TCON, "isrc": TSRC,
}
MP4_ATOMS = {
    "title": "\xa9nam", "artist": "\xa9ART", "album": "\xa9alb", "albumartist": "aART",
    "date": "\xa9day", "genre": "\xa9gen", "isrc": "----:com.apple.iTunes:ISRC",
}
VORBIS_KEYS = {
    "title": "title", "artist": "artist", "album": "album", "albumartist": "albumartist",
    "date": "date", "genre": "genre", "isrc": "isrc",
}
# our name -> (ID3/MP4 description, Vorbis key)
MB_IDS = {
    "mb_album": ("MusicBrainz Album Id", "musicbrainz_albumid"),
    "mb_releasegroup": ("MusicBrainz Release Group Id", "musicbrainz_releasegroupid"),
}


class UnreadableAudio(Exception):
    pass


def _open(path: Path):
    try:
        audio = mutagen.File(path)
    except (mutagen.MutagenError, OSError) as exc:
        raise UnreadableAudio(f"Could not read this audio file: {exc}") from exc
    if audio is None or audio.info is None:
        raise UnreadableAudio("This file is not a supported audio format")
    return audio


def _number(value) -> int | None:
    try:
        return int(str(value).split("/")[0]) or None
    except ValueError:
        return None


def read(path: Path) -> dict:
    audio = _open(path)
    tags = audio.tags
    out: dict = {}
    if isinstance(audio, MP4):
        for name, atom in MP4_ATOMS.items():
            value = (tags or {}).get(atom)
            if value:
                first = value[0]
                out[name] = first.decode("utf-8", "replace") if isinstance(first, bytes) else str(first)
        for name, atom in (("track", "trkn"), ("disc", "disk")):
            value = (tags or {}).get(atom)
            if value and value[0][0]:
                out[name] = value[0][0]
        has_art = bool((tags or {}).get("covr"))
    elif isinstance(tags, ID3):
        for name, frame in ID3_FRAMES.items():
            value = tags.get(frame.__name__)
            if value and value.text:
                out[name] = str(value.text[0])
        for name, key in (("track", "TRCK"), ("disc", "TPOS")):
            if tags.get(key) and (n := _number(tags[key].text[0])):
                out[name] = n
        has_art = bool(tags.getall("APIC"))
    else:
        for name, key in VORBIS_KEYS.items():
            value = (tags or {}).get(key)
            if value:
                out[name] = str(value[0])
        for name, key in (("track", "tracknumber"), ("disc", "discnumber")):
            value = (tags or {}).get(key)
            if value and (n := _number(value[0])):
                out[name] = n
        has_art = bool(getattr(audio, "pictures", None)) or bool(
            (tags or {}).get("metadata_block_picture"))
    out = {k: v.strip() if isinstance(v, str) else v for k, v in out.items()}
    return {
        "tags": {k: v for k, v in out.items() if v},
        "duration": round(float(audio.info.length), 2),
        "bitrate": getattr(audio.info, "bitrate", None),
        "format": path.suffix.lstrip(".").upper(),
        "has_art": has_art,
    }


def album_id(path: Path) -> str | None:
    """The MusicBrainz release this file was tagged from."""
    audio = _open(path)
    tags, (desc, key) = audio.tags or {}, MB_IDS["mb_album"]
    if isinstance(audio, MP4):
        value = tags.get(f"----:com.apple.iTunes:{desc}")
        return bytes(value[0]).decode("ascii", "ignore") or None if value else None
    if isinstance(tags, ID3):
        frame = tags.get(f"TXXX:{desc}")
        return str(frame.text[0]) or None if frame and frame.text else None
    value = tags.get(key)
    return str(value[0]) or None if value else None


def write(path: Path, meta: dict, fields: list[str], cover: tuple[bytes, str] | None) -> None:
    """Write the enabled fields. Anything not provided keeps its existing value."""
    enabled = set(fields)
    values = {k: str(meta[k]) for k in VORBIS_KEYS if k in enabled and meta.get(k)}
    numbers = {
        name: (meta[name], meta.get(f"{name}_total") or 0)
        for name in ("track", "disc") if name in enabled and meta.get(name)
    }
    ids = {k: meta[k] for k in MB_IDS if "musicbrainz" in enabled and meta.get(k)}
    recording = meta.get("mb_recording") if "musicbrainz" in enabled else None

    audio = _open(path)
    if isinstance(audio, MP4):
        _write_mp4(audio, values, numbers, ids, recording, cover)
    elif isinstance(audio.tags, ID3) or path.suffix.lower() in {".mp3", ".wav", ".aiff", ".aif"}:
        _write_id3(audio, values, numbers, ids, recording, cover)
    else:
        _write_vorbis(audio, values, numbers, ids, recording, cover)


def _write_id3(audio, values, numbers, ids, recording, cover):
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    for name, value in values.items():
        tags.setall(ID3_FRAMES[name].__name__, [ID3_FRAMES[name](encoding=3, text=[value])])
    for name, frame in (("track", TRCK), ("disc", TPOS)):
        if name in numbers:
            n, total = numbers[name]
            tags.setall(frame.__name__, [
                frame(encoding=3, text=[f"{n}/{total}" if total else str(n)])])
    for name, value in ids.items():
        desc = MB_IDS[name][0]
        tags.setall(f"TXXX:{desc}", [TXXX(encoding=3, desc=desc, text=[value])])
    if recording:
        owner = "http://musicbrainz.org"
        tags.setall(f"UFID:{owner}", [UFID(owner=owner, data=recording.encode("ascii"))])
    if cover:
        data, mime = cover
        tags.setall("APIC", [APIC(encoding=0, mime=mime, type=3, desc="", data=data)])
    audio.save()


def _write_mp4(audio, values, numbers, ids, recording, cover):
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    for name, value in values.items():
        atom = MP4_ATOMS[name]
        tags[atom] = [MP4FreeForm(value.encode()) if atom.startswith("----") else value]
    if "track" in numbers:
        tags["trkn"] = [numbers["track"]]
    if "disc" in numbers:
        tags["disk"] = [numbers["disc"]]
    freeform = {MB_IDS[k][0]: v for k, v in ids.items()}
    if recording:
        freeform["MusicBrainz Track Id"] = recording
    for desc, value in freeform.items():
        tags[f"----:com.apple.iTunes:{desc}"] = [MP4FreeForm(value.encode())]
    if cover:
        data, mime = cover
        kind = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
        tags["covr"] = [MP4Cover(data, imageformat=kind)]
    audio.save()


def _write_vorbis(audio, values, numbers, ids, recording, cover):
    if audio.tags is None:
        audio.add_tags()
    for name, value in values.items():
        audio[VORBIS_KEYS[name]] = [value]
    for name in numbers:
        n, total = numbers[name]
        audio[f"{name}number"] = [str(n)]
        if total:
            audio[f"{name}total"] = [str(total)]
    for name, value in ids.items():
        audio[MB_IDS[name][1]] = [value]
    if recording:
        audio["musicbrainz_trackid"] = [recording]
    if cover:
        picture = Picture()
        picture.data, picture.mime = cover
        picture.type = 3
        if isinstance(audio, FLAC):
            audio.clear_pictures()
            audio.add_picture(picture)
        else:
            audio["metadata_block_picture"] = [base64.b64encode(picture.write()).decode("ascii")]
    audio.save()
