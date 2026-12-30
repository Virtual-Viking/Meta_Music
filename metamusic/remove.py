"""Take tracks out of the library for good, without touching the files in the inbox."""

import ctypes
import os
import time
from ctypes import wintypes
from pathlib import Path

from .db import Database
from .exporter import ExportError
from .library import Library

FO_DELETE = 3
ALLOW_UNDO, NO_CONFIRMATION, SILENT, NO_ERROR_UI, WARN_IF_PERMANENT = 0x40, 0x10, 0x4, 0x400, 0x4000


class _FileOperation(ctypes.Structure):
    _fields_ = [
        ("window", wintypes.HWND), ("action", wintypes.UINT), ("source", wintypes.LPCWSTR),
        ("target", wintypes.LPCWSTR), ("flags", ctypes.c_ushort), ("aborted", wintypes.BOOL),
        ("names", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]


def recycle(path: Path) -> None:
    """Move a file to the Recycle Bin."""
    operation = _FileOperation(
        action=FO_DELETE, source=f"{path}\0",
        flags=ALLOW_UNDO | NO_CONFIRMATION | SILENT | NO_ERROR_UI | WARN_IF_PERMANENT)
    failed = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if failed or operation.aborted or path.exists():
        raise OSError("Windows could not move this file to the Recycle Bin. It may be playing.")


def _tidy(folder: Path, root: Path) -> None:
    """Remove folders that are now empty, but never the library folder itself."""
    root = root.resolve()
    while folder.resolve() != root and folder.resolve().is_relative_to(root):
        if not folder.is_dir() or any(folder.iterdir()):
            return
        folder.rmdir()
        folder = folder.parent


def remove_tracks(db: Database, library: Library, ids: list[int]) -> dict:
    """Delete library files. A file whose original is gone goes to the Recycle Bin instead."""
    root = Path(db.settings()["export"])
    removed, recycled, failed = 0, 0, []
    for id_ in ids:
        path = library.path(id_)
        if not path:
            continue
        if not path.resolve().is_relative_to(root.resolve()):
            failed.append(path.name)
            continue
        jobs = db.query("SELECT id, path FROM jobs WHERE export_path = ? AND status = 'done'", (str(path),))
        sources = [j["path"] for j in jobs] + [h["source"] for h in db.query(
            "SELECT source FROM history WHERE export_path = ? AND undone IS NULL", (str(path),))]
        try:
            if any(Path(source).is_file() for source in sources):
                os.unlink(path)
            else:
                recycle(path)
                recycled += 1
        except OSError:
            failed.append(path.name)
            continue
        removed += 1
        for job in jobs:
            # The job stays, so the inbox remembers this file and does not export it again.
            db.transition(job["id"], ("done",), status="removed", export_path=None)
        db.execute("UPDATE history SET undone = ? WHERE export_path = ? AND undone IS NULL", (time.time(), str(path)))
        try:
            _tidy(path.parent, root)
        except OSError:
            pass  # another program is using the folder
    if removed:
        library.scan()
    return {"removed": removed, "recycled": recycled, "failed": failed}


def remove_job(db: Database, library: Library, job: dict) -> None:
    """Take a file off the inbox list, along with its exported copy."""
    if job["status"] == "done" and job["export_path"]:
        rows = db.query("SELECT id FROM tracks WHERE path = ?", (job["export_path"],))
        if rows and Path(job["export_path"]).is_file():
            if remove_tracks(db, library, [rows[0]["id"]])["failed"]:
                raise ExportError("The exported file could not be removed. It may be playing.")
            return
    if not db.transition(job["id"], ("done", "failed", "ignored", "review", "waiting"), status="removed", export_path=None):
        raise ExportError("This file is being processed. Try again in a moment.")
