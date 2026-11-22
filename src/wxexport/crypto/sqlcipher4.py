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


def scan_table_names4(src: Path, aes_key: bytes, targets: set[str],
                      max_pages: int = 512) -> set[str]:
    """在解密后的前 ``max_pages`` 页里查找 sqlite_master 中的表名。

    4.x 的会话与消息分片之间没有外部映射，只能读分片的 schema。完整解密大分片
    成本高，这里只解密前缀页并搜索表名，供 ``--chat`` 的按需解密使用。
    """
    if len(aes_key) != 32 or not targets:
        return set()
    remaining = {name.encode("utf-8"): name for name in targets}
    found: set[str] = set()
    with src.open("rb") as fh:
        for page_no in range(1, max_pages + 1):
            page = fh.read(PAGE_SIZE)
            if len(page) < PAGE_SIZE:
                break
            ciphertext = page[16:USABLE] if page_no == 1 else page[:USABLE]
            iv = page[USABLE:USABLE + 16]
            try:
                plain = AES.new(aes_key, AES.MODE_CBC, iv).decrypt(ciphertext)
            except ValueError:
                break
            for raw, name in list(remaining.items()):
                if raw in plain:
                    found.add(name)
                    del remaining[raw]
            if not remaining:
                break
    return found


WAL_MAGIC = (0x377F0682, 0x377F0683)


def _decrypt_wal_page(page: bytes, aes_key: bytes, page_no: int) -> bytes:
    iv = page[USABLE:USABLE + 16]
    if page_no == 1:
        plain = AES.new(aes_key, AES.MODE_CBC, iv).decrypt(page[16:USABLE])
        return SQLITE_MAGIC + plain + b"\x00" * RESERVE
    plain = AES.new(aes_key, AES.MODE_CBC, iv).decrypt(page[:USABLE])
    return plain + b"\x00" * RESERVE


def read_wal4(wal: Path, aes_key: bytes, mac_key: bytes | None = None,
              verify: bool = True) -> dict:
    """解析并解密 SQLCipher WAL，返回已提交的帧。

    WAL 头与帧头是明文，帧内页数据与主库使用同一套密钥。返回的 ``frames``
    已按提交顺序排列，并截断到最后一个提交帧。
    """
    data = wal.read_bytes()
    if len(data) < 32:
        return {"frames": [], "frames_total": 0, "pages": 0,
                "bad_pages": [], "tail": 0}
    magic, _version, page_size, _ckpt, salt1, salt2, _c1, _c2 = struct.unpack(
        ">IIIIIIII", data[:32]
    )
    if magic not in WAL_MAGIC or page_size != PAGE_SIZE:
        raise Decrypt4Error(
            f"{wal.name} WAL 头不支持（magic={magic:#x}, page_size={page_size}）"
        )

    frames: list[tuple[int, int, bytes]] = []
    bad_pages: list[int] = []
    offset = 32
    total = 0
    frame_salt: tuple[int, int] | None = None
    while offset + 24 + PAGE_SIZE <= len(data):
        page_no, commit, fs1, fs2, _fc1, _fc2 = struct.unpack(
            ">IIIIII", data[offset:offset + 24]
        )
        if frame_salt is None:
            frame_salt = (fs1, fs2)
        elif (fs1, fs2) != frame_salt:
            break  # 进入下一轮 WAL 或旧帧，忽略后续
        if page_no == 0:
            break
        page = data[offset + 24:offset + 24 + PAGE_SIZE]
        total += 1
        if verify and mac_key and not mac_ok(mac_key, page, page_no):
            bad_pages.append(page_no)
            break
        try:
            plain = _decrypt_wal_page(page, aes_key, page_no)
        except ValueError:
            bad_pages.append(page_no)
            break
        frames.append((page_no, commit, plain))
        offset += 24 + PAGE_SIZE

    last_commit = -1
    for index, (_page_no, commit, _plain) in enumerate(frames):
        if commit:
            last_commit = index
    applied = frames[:last_commit + 1] if last_commit >= 0 else []
    pages = max((commit for _p, commit, _d in applied), default=0)
    return {
        "frames": applied,
        "frames_total": total,
        "pages": pages,
        "bad_pages": bad_pages,
        "tail": len(data) - offset,
    }


def apply_wal4(dst: Path, wal: Path, aes_key: bytes,
               mac_key: bytes | None = None, verify: bool = True) -> dict:
    """把 WAL 中已提交的页合并进已解密的数据库副本。"""
    info = read_wal4(wal, aes_key, mac_key, verify)
    frames = info["frames"]
    if not frames:
        return {**info, "db_size": 0}

    latest: dict[int, bytes] = {}
    db_size = 0
    for page_no, commit, plain in frames:
        latest[page_no] = plain
        if commit:
            db_size = commit
    if db_size <= 0:
        return {**info, "db_size": 0}

    need = db_size * PAGE_SIZE
    with dst.open("r+b") as handle:
        for page_no, plain in latest.items():
            start = (page_no - 1) * PAGE_SIZE
            if start >= need:
                continue
            handle.seek(start)
            handle.write(plain)
        handle.truncate(need)
    return {**info, "db_size": db_size}


def decrypt_db4(src: Path, dst: Path, aes_key: bytes, mac_key: bytes | None = None,
                verify: bool = True, progress=None, wal: Path | None = None) -> dict:
    """逐页解密 4.x 数据库，返回页数、坏页等统计。

    ``progress(done, total)`` 会在解密过程中按约 1% 的间隔回调，用于命令行进度。
    若提供 ``wal``，会在写出主库后把 WAL 中已提交的页合并进来。
    """
    if len(aes_key) != 32:
        raise Decrypt4Error(f"AES key 应为 32 字节，实际 {len(aes_key)}")
    src_bytes = src.stat().st_size
    pages = src_bytes // PAGE_SIZE
    if pages == 0:
        raise Decrypt4Error(f"{src.name} 过小，不是有效数据库")
    if src_bytes % PAGE_SIZE:
        pages += 1

    bad_pages: list[int] = []
    step = max(1, pages // 100)
    written = 0
    dst.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as reader, dst.open("wb") as writer:
        for index in range(pages):
            page_no = index + 1
            page = reader.read(PAGE_SIZE)
            if len(page) < PAGE_SIZE:
                page += b"\x00" * (PAGE_SIZE - len(page))
            ciphertext = page[16:USABLE] if page_no == 1 else page[:USABLE]
            iv = page[USABLE:USABLE + 16]
            if verify and mac_key and not mac_ok(mac_key, page, page_no):
                bad_pages.append(page_no)
            try:
                plain = AES.new(aes_key, AES.MODE_CBC, iv).decrypt(ciphertext)
            except ValueError:
                bad_pages.append(page_no)
                plain = b"\x00" * len(ciphertext)
            chunk = (SQLITE_MAGIC + plain) if page_no == 1 else plain
            chunk += b"\x00" * RESERVE
            writer.write(chunk)
            written += len(chunk)
            if progress and (index % step == 0 or page_no == pages):
                progress(page_no, pages)

    result = {
        "db": src.name,
        "pages": pages,
        "bytes": written,
        "bad_pages": bad_pages,
        "src_bytes": src_bytes,
        "wal_frames": 0,
        "wal_pages": 0,
    }
    if wal is not None and wal.is_file() and wal.stat().st_size > 32:
        info = apply_wal4(dst, wal, aes_key, mac_key, verify)
        result["wal_frames"] = info["frames_total"]
        result["wal_pages"] = info["db_size"]
        result["bad_pages"] = bad_pages + info.get("bad_pages", [])
    return result
