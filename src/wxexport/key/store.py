"""密钥的 DPAPI 加密缓存（仅当前 Windows 用户可解）。"""

from __future__ import annotations

import ctypes
import json
from ctypes import wintypes
from pathlib import Path

CRYPTPROTECT_UI_FORBIDDEN = 0x01


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> DATA_BLOB:
    buf = ctypes.create_string_buffer(data, len(data))
    return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _blob_bytes(blob: DATA_BLOB) -> bytes:
    return ctypes.string_at(blob.pbData, blob.cbData)


def protect(data: bytes) -> bytes:
    out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(_blob(data)), None, None, None, None,
        CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out),
    ):
        raise OSError("CryptProtectData 失败")
    try:
        return _blob_bytes(out)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def unprotect(data: bytes) -> bytes:
    out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(_blob(data)), None, None, None, None,
        CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out),
    ):
        raise OSError("CryptUnprotectData 失败")
    try:
        return _blob_bytes(out)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def save(path: Path, key_hex: str, profile: str) -> None:
    payload = json.dumps({"key": key_hex, "profile": profile}).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(protect(payload))


def load(path: Path) -> tuple[str, str] | None:
    if not path.exists():
        return None
    try:
        data = json.loads(unprotect(path.read_bytes()))
        return data["key"], data["profile"]
    except Exception:
        return None
