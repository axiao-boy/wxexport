from __future__ import annotations

import hashlib
import hmac
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from Crypto.Cipher import AES

from wxexport.crypto.sqlcipher4 import (
    PAGE_SIZE, RESERVE, SQLITE_MAGIC, USABLE,
    apply_wal4, decrypt_db4, mac_ok, page1_ok, scan_table_names4,
)

AES_KEY = bytes(range(32))
MAC_KEY = bytes(range(32, 64))
SALT = b"s" * 16


def seal_page(plain: bytes, page_no: int, salt: bytes = SALT) -> bytes:
    iv = bytes((page_no + i) % 256 for i in range(16))
    ciphertext = AES.new(AES_KEY, AES.MODE_CBC, iv).encrypt(plain)
    mac = hmac.new(
        MAC_KEY,
        ciphertext + iv + struct.pack("<I", page_no),
        hashlib.sha512,
    ).digest()
    if page_no == 1:
        return salt + ciphertext + iv + mac
    return ciphertext + iv + mac


def page1_plain() -> bytes:
    body = bytearray(USABLE - 16)
    body[0:5] = b"\x10\x00\x02\x02\x50"
    body[8:16] = b"testpage"
    return bytes(body)


def page_plain(marker: bytes = b"\x0d") -> bytes:
    body = bytearray(USABLE)
    body[0:1] = marker
    body[8:16] = b"payload!"
    return bytes(body)


def plain_db_bytes(page2_marker: bytes = b"\x0d") -> bytes:
    """构造已解密形态的数据库，作为 WAL 合并的输入。"""
    return (SQLITE_MAGIC + page1_plain() + b"\x00" * RESERVE
            + page_plain(page2_marker) + b"\x00" * RESERVE)


class SQLCipher4Test(unittest.TestCase):
    def test_page1_and_mac(self):
        plain = page1_plain()
        page = seal_page(plain, 1)
        self.assertEqual(len(page), PAGE_SIZE)
        self.assertTrue(page1_ok(AES_KEY, page))
        self.assertTrue(mac_ok(MAC_KEY, page, 1))
        page = bytearray(page)
        page[-1] ^= 0xFF
        self.assertFalse(mac_ok(MAC_KEY, bytes(page), 1))

    def test_decrypt_two_pages(self):
        db = seal_page(page1_plain(), 1) + seal_page(page_plain(), 2)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "a.db"
            dst = Path(tmp) / "a.plain"
            src.write_bytes(db)
            result = decrypt_db4(src, dst, AES_KEY, MAC_KEY)
            data = dst.read_bytes()
        self.assertEqual(result["pages"], 2)
        self.assertEqual(result["bad_pages"], [])
        self.assertTrue(data.startswith(SQLITE_MAGIC))
        self.assertEqual(data[24:32], b"testpage")
        self.assertEqual(data[PAGE_SIZE], 0x0D)
        self.assertEqual(data[PAGE_SIZE + 8:PAGE_SIZE + 16], b"payload!")

    def test_scan_table_names(self):
        name = "Msg_0123456789abcdef0123456789abcdef"
        body = bytearray(USABLE)
        body[:len(name)] = name.encode()
        db = seal_page(page1_plain(), 1) + seal_page(bytes(body), 2)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "m.db"
            src.write_bytes(db)
            found = scan_table_names4(src, AES_KEY, {name, "Msg_ffff"})
        self.assertEqual(found, {name})

    def test_scan_stops_before_missing_pages(self):
        db = seal_page(page1_plain(), 1)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "m.db"
            src.write_bytes(db)
            found = scan_table_names4(src, AES_KEY, {"Msg_ffff"}, max_pages=8)
        self.assertEqual(found, set())

    def test_wal_commit_and_salt_boundary(self):
        base = plain_db_bytes(b"\x0d")
        updated_page2 = page_plain(b"\x0a")
        salt1, salt2 = 0x11223344, 0x55667788
        header = struct.pack(
            ">IIIIIIII", 0x377F0682, 3007000, PAGE_SIZE, 0, salt1, salt2, 0, 0
        )

        def frame(page_no: int, commit: int, page: bytes, salts=(salt1, salt2)):
            return struct.pack(
                ">IIIIII", page_no, commit, salts[0], salts[1], 0, 0
            ) + page

        wal = (
            header
            + frame(2, 0, seal_page(updated_page2, 2))
            + frame(2, 2, seal_page(updated_page2, 2))
            + frame(2, 3, seal_page(page_plain(b"\x05"), 2), (salt1 + 1, salt2))
            + b"trailing"
        )
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "a.plain"
            wal_path = Path(tmp) / "a.plain-wal"
            db_path.write_bytes(base)
            wal_path.write_bytes(wal)
            result = apply_wal4(db_path, wal_path, AES_KEY, MAC_KEY)
            data = db_path.read_bytes()
        self.assertEqual(result["frames_total"], 2)
        self.assertEqual(result["db_size"], 2)
        self.assertEqual(len(data), PAGE_SIZE * 2)
        self.assertEqual(data[PAGE_SIZE], 0x0A)
        self.assertEqual(data[PAGE_SIZE + 8:PAGE_SIZE + 16], b"payload!")

    def test_wal_ignores_uncommitted_tail(self):
        base = plain_db_bytes(b"\x0d")
        salt1, salt2 = 1, 2
        header = struct.pack(
            ">IIIIIIII", 0x377F0682, 3007000, PAGE_SIZE, 0, salt1, salt2, 0, 0
        )
        pending = page_plain(b"\x05")
        frame = struct.pack(">IIIIII", 2, 0, salt1, salt2, 0, 0) + seal_page(
            pending, 2
        )
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "a.plain"
            wal_path = Path(tmp) / "a.plain-wal"
            db_path.write_bytes(base)
            wal_path.write_bytes(header + frame)
            result = apply_wal4(db_path, wal_path, AES_KEY, MAC_KEY)
            data = db_path.read_bytes()
        self.assertEqual(result["frames_total"], 1)
        self.assertEqual(result["db_size"], 0)
        self.assertEqual(data[PAGE_SIZE], 0x0D)


if __name__ == "__main__":
    unittest.main()
