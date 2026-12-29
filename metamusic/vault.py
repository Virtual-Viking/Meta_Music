"""Encrypt secrets so that only this Windows user can read them (DPAPI)."""

import ctypes
import json
import os
from ctypes import wintypes
from pathlib import Path

NO_PROMPT = 0x1


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _run(function, data: bytes) -> bytes:
    source = _Blob(len(data), ctypes.cast(ctypes.create_string_buffer(data, len(data)),
                                         ctypes.POINTER(ctypes.c_char)))
    result = _Blob()
    if not function(ctypes.byref(source), None, None, None, None, NO_PROMPT, ctypes.byref(result)):
        raise OSError("Windows could not process the saved sign-in")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(result.data, ctypes.c_void_p))


def save(path: Path, value: dict) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_bytes(_run(ctypes.windll.crypt32.CryptProtectData, json.dumps(value).encode()))
    os.replace(temp, path)


def load(path: Path) -> dict | None:
    """The saved value, or None if there is none or it belongs to another user."""
    try:
        return json.loads(_run(ctypes.windll.crypt32.CryptUnprotectData, path.read_bytes()))
    except (OSError, ValueError):
        return None
