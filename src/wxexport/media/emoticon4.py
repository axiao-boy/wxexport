"""微信 4.x 表情缓存离线解密。

4.2.x 的 ``cache/<月>/Emoticon/<xx>/<md5>`` 是整文件 AES-CBC + PKCS#7：
实测样本 17376 字节，去填充后 17363 字节，仍是合法 JPG。
密钥无法从数据库、``key_info.db`` 或进程内存静态提取，所以这里只提供
“密钥注入 + 校验 + DPAPI 缓存”的离线解码框架：

- 密钥来源：``--emoticon-key`` / ``WXEXPORT_EMOTICON_KEY`` / DPAPI 缓存；
- 校验三重：PKCS#7 合法、图片魔数可识别、明文 MD5 等于缓存文件名。

任何一项不满足都返回 ``None``，避免错误密钥产出“看似成功”的垃圾数据。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from Crypto.Cipher import AES

from .resolver import sniff_ext

ENV_KEY = "WXEXPORT_EMOTICON_KEY"
ENV_IV = "WXEXPORT_EMOTICON_IV"
KEY_FILE = "emoticon_key4.bin"

BLOCK = 16
DEFAULT_IV = b"\x00" * BLOCK
STICKER_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


def _parse_hex(value: str | None, sizes: tuple[int, ...]) -> bytes | None:
    if not value:
        return None
    text = value.strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    if not text:
        return None
    try:
        raw = bytes.fromhex(text)
    except ValueError:
        return None
    return raw if len(raw) in sizes else None


def parse_key(value: str | None) -> bytes | None:
    """解析 16/24/32 字节 AES 密钥（hex）。"""
    return _parse_hex(value, (16, 24, 32))


def parse_iv(value: str | None) -> bytes | None:
    """解析 16 字节 CBC IV（hex）。"""
    return _parse_hex(value, (BLOCK,))


def unpad(data: bytes) -> bytes | None:
    """PKCS#7 去填充；非法时返回 None。"""
    if not data or len(data) % BLOCK:
        return None
    size = data[-1]
    if not 1 <= size <= BLOCK:
        return None
    if data[-size:] != bytes([size]) * size:
        return None
    return data[:-size]


def decrypt_sticker(data: bytes, key: bytes, iv: bytes = DEFAULT_IV,
                    expected_md5: str | None = None
                    ) -> tuple[bytes, str] | None:
    """解密整文件 AES-CBC 的表情缓存。

    ``expected_md5`` 为缓存文件名中的明文 MD5；提供时会做强校验。
    """
    if len(data) < BLOCK * 2 or len(data) % BLOCK:
        return None
    try:
        plain = AES.new(key, AES.MODE_CBC, iv).decrypt(data)
    except ValueError:
        return None
    plain = unpad(plain)
    if plain is None:
        return None
    ext = sniff_ext(plain)
    if ext not in STICKER_EXT:
        return None
    expected = (expected_md5 or "").strip().lower()
    if len(expected) == 32 and hashlib.md5(plain).hexdigest() != expected:
        return None
    return plain, ext


def load_cached(work_dir: Path | None, account: str) -> tuple[bytes, bytes] | None:
    """读取 DPAPI 缓存的 (密钥, IV)；账号不匹配或损坏时返回 None。"""
    if work_dir is None:
        return None
    path = Path(work_dir) / KEY_FILE
    if not path.exists():
        return None
    try:
        from ..key import store as key_store

        payload = json.loads(key_store.unprotect(path.read_bytes()))
    except Exception:
        return None
    if payload.get("account") != account:
        return None
    key = parse_key(payload.get("key"))
    if key is None:
        return None
    iv = parse_iv(payload.get("iv")) or DEFAULT_IV
    return key, iv


def save_cached(work_dir: Path | None, account: str, key: bytes,
                iv: bytes = DEFAULT_IV) -> None:
    """把密钥写入 DPAPI 缓存，仅当前 Windows 用户可解。"""
    if work_dir is None:
        return
    payload = {
        "account": account,
        "key": key.hex(),
        "iv": iv.hex(),
    }
    try:
        from ..key import store as key_store

        path = Path(work_dir) / KEY_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(key_store.protect(json.dumps(payload).encode()))
    except Exception:
        pass
