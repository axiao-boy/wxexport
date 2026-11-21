"""微信 4.x SQLCipher 4 页解密。

4.x 不再由口令派生密钥：每个库在内存中各有一组 32 字节 AES key 与 32 字节
HMAC key，直接用于页解密。页格式：

- page_size=4096，reserve=80，可用区 4016 字节；
- 第 1 页前 16 字节是明文 salt，密文为 [16, 4016)，IV 为 [4016, 4032)，
  HMAC-SHA512 为 [4032, 4096)；
- 其它页密文 [0, 4016)，IV/HMAC 位置相同；
- 解密后第 1 页需要补回 SQLite 文件头 magic。
"""

from __future__ import annotations

import hashlib
import hmac
import struct
from pathlib import Path

from Crypto.Cipher import AES

PAGE_SIZE = 4096
RESERVE = 80
USABLE = PAGE_SIZE - RESERVE
SQLITE_MAGIC = b"SQLite format 3\x00"


class Decrypt4Error(Exception):
    pass


def page1_ok(aes_key: bytes, page: bytes) -> bool:
    """用首页密文验证 AES key：明文应从 SQLite 头第 16 字节开始。"""
    if len(page) < PAGE_SIZE or len(aes_key) < 32:
        return False
    try:
        dec = AES.new(aes_key[:32], AES.MODE_CBC,
                      page[USABLE:USABLE + 16]).decrypt(page[16:USABLE])
    except ValueError:
        return False
    return (dec[0:2] == b"\x10\x00" and dec[2] in (1, 2)
            and dec[3] in (1, 2) and dec[4] == RESERVE)


def mac_ok(mac_key: bytes, page: bytes, page_no: int = 1) -> bool:
    """校验单页 HMAC-SHA512。"""
    if len(page) < PAGE_SIZE or len(mac_key) < 32:
        return False
    ciphertext = page[16:USABLE] if page_no == 1 else page[:USABLE]
    msg = ciphertext + page[USABLE:USABLE + 16] + struct.pack("<I", page_no)
    expect = hmac.new(mac_key[:32], msg, hashlib.sha512).digest()
    return hmac.compare_digest(expect, page[USABLE + 16:USABLE + 16 + 64])


def db_page1_ok(src: Path, aes_key: bytes) -> bool:
    with src.open("rb") as fh:
        return page1_ok(aes_key, fh.read(PAGE_SIZE))


def db_mac_ok(src: Path, mac_key: bytes) -> bool:
    with src.open("rb") as fh:
        return mac_ok(mac_key, fh.read(PAGE_SIZE))


def decrypt_db4(src: Path, dst: Path, aes_key: bytes, mac_key: bytes | None = None,
                verify: bool = True, progress=None) -> dict:
    """逐页解密 4.x 数据库，返回页数、坏页等统计。

    ``progress(done, total)`` 会在解密过程中按约 1% 的间隔回调，用于命令行进度。
    """
    if len(aes_key) != 32:
        raise Decrypt4Error(f"AES key 应为 32 字节，实际 {len(aes_key)}")
    data = src.read_bytes()
    pages = len(data) // PAGE_SIZE
    if pages == 0:
        raise Decrypt4Error(f"{src.name} 过小，不是有效数据库")
    if len(data) % PAGE_SIZE:
        pages += 1

    out = bytearray()
    bad_pages: list[int] = []
    step = max(1, pages // 100)
    for index in range(pages):
        page_no = index + 1
        page = data[index * PAGE_SIZE:(index + 1) * PAGE_SIZE]
        if len(page) < PAGE_SIZE:
            page = page + b"\x00" * (PAGE_SIZE - len(page))
        ciphertext = page[16:USABLE] if page_no == 1 else page[:USABLE]
        iv = page[USABLE:USABLE + 16]
        if verify and mac_key and not mac_ok(mac_key, page, page_no):
            bad_pages.append(page_no)
        try:
            plain = AES.new(aes_key, AES.MODE_CBC, iv).decrypt(ciphertext)
        except ValueError:
            bad_pages.append(page_no)
            plain = b"\x00" * len(ciphertext)
        out += (SQLITE_MAGIC + plain) if page_no == 1 else plain
        out += b"\x00" * RESERVE
        if progress and (index % step == 0 or page_no == pages):
            progress(page_no, pages)

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(bytes(out))
    return {
        "db": src.name,
        "pages": pages,
        "bytes": len(out),
        "bad_pages": bad_pages,
        "src_bytes": len(data),
    }
