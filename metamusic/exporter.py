"""Create the tagged copy in the export folder. Source files are never modified."""

import os
import re
import shutil
import threading
import uuid
from pathlib import Path

from . import tags

TOKENS = ("title", "artist", "album", "albumartist", "year", "track", "disc")
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10))}
TEMP_PREFIX = ".metamusic-"
_name_lock = threading.Lock()


class ExportError(Exception):
    pass


def safe_name(text: str) -> str:
    """Make one path segment valid on Windows."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)
    text = " ".join(text.split())[:120].rstrip(". ")
    if text.split(".")[0].upper() in RESERVED:
        text = f"_{text}"
    return text


def check_template(template: str) -> None:
    unknown = set(re.findall(r"\{([^{}]*)\}", template)) - set(TOKENS)
    if unknown:
        raise ValueError(f"Unknown naming placeholder: {{{sorted(unknown)[0]}}}")
    if "{title}" not in template.replace("\\", "/").split("/")[-1]:
        raise ValueError("The file name part of the naming pattern must include {title}")


def relative_path(template: str, meta: dict, suffix: str) -> Path:
    track = f"{meta['track']:02d}" if meta.get("track") else ""
    if track and (meta.get("disc_total") or 1) > 1 and meta.get("disc"):
        track = f"{meta['disc']}-{track}"
    values = {
        "title": meta["title"],
        "artist": meta.get("artist") or "Unknown Artist",
        "albumartist": meta.get("albumartist") or meta.get("artist") or "Unknown Artist",
        "album": meta.get("album") or "Singles",
        "year": str(meta.get("date") or "")[:4],
        "track": track,
        "disc": str(meta.get("disc") or ""),
    }
    parts = []
    for segment in template.replace("\\", "/").split("/"):
        filled = re.sub(r"\{(\w+)\}", lambda m: values[m.group(1)], segment)
        # Tidy what is left behind by an empty placeholder: "01 - ", "()" and so on.
        filled = re.sub(r"\(\s*\)|\[\s*\]", "", filled)
        filled = re.sub(r"^\s*[-.]\s+|\s+-\s*$", "", filled)
        if name := safe_name(filled):
            parts.append(name)
    if not parts:
        parts = ["Untitled"]
    return Path(*parts[:-1], parts[-1] + suffix.lower())


def _free_path(target: Path) -> Path:
    candidate, n = target, 2
    while candidate.exists():
        candidate = target.with_name(f"{target.stem} ({n}){target.suffix}")
        n += 1
    return candidate


def export(source: Path, meta: dict, settings: dict, cover: tuple[bytes, str] | None) -> Path:
    root = Path(settings["export"])
    if not source.is_file():
        raise ExportError("The original file is no longer in the inbox")
    target = root / relative_path(settings["naming"], meta, source.suffix)
    temp = root / f"{TEMP_PREFIX}{uuid.uuid4().hex}{source.suffix.lower()}"
    try:
        root.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, temp)
        tags.write(temp, meta, settings["fields"], cover)
        target.parent.mkdir(parents=True, exist_ok=True)
        with _name_lock:
            target = _free_path(target)
            os.rename(temp, target)
    except OSError as exc:
        raise ExportError(f"Could not write the export: {exc.strerror or exc}") from exc
    finally:
        temp.unlink(missing_ok=True)
    return target


def settle_name(exported: Path, wanted: Path) -> Path:
    """Use the plain name once the file that was holding it is gone."""
    with _name_lock:
        if exported == wanted or wanted.exists():
            return exported
        try:
            wanted.parent.mkdir(parents=True, exist_ok=True)
            os.rename(exported, wanted)
        except OSError:
            return exported
    return wanted


def remove_export(exported: Path, source: Path, root: Path) -> None:
    """Undo an export, refusing if that would delete the only copy."""
    if not source.is_file():
        raise ExportError("The original file is gone, so this export is the only copy. Nothing was removed.")
    if not exported.resolve().is_relative_to(root.resolve()):
        raise ExportError("This file is outside the current export folder. Nothing was removed.")
    try:
        exported.unlink(missing_ok=True)
        folder = exported.parent
        while folder.resolve() != root.resolve() and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            folder = folder.parent
    except OSError as exc:
        raise ExportError(f"Could not remove the export: {exc.strerror or exc}") from exc
