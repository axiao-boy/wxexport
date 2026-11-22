from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from Crypto.Cipher import AES

from wxexport.media import emoticon4
from wxexport.media.resolver4 import MediaResolver4
from wxexport.model.entities import Attachment, Message
from wxexport.schema.wechat3 import RawMessage

KEY = bytes.fromhex("00112233445566778899aabbccddeeff")
IV = b"\x00" * 16
GIF = b"GIF89a" + b"\x00" * 40


def encrypt(data: bytes, key: bytes = KEY, iv: bytes = IV) -> bytes:
    size = 16 - len(data) % 16
    return AES.new(key, AES.MODE_CBC, iv).encrypt(data + bytes([size]) * size)


class DecoderTest(unittest.TestCase):
    def test_parse_key_accepts_hex_variants(self):
        self.assertEqual(emoticon4.parse_key(KEY.hex()), KEY)
        self.assertEqual(emoticon4.parse_key("0x" + KEY.hex().upper()), KEY)
        self.assertIsNone(emoticon4.parse_key("zzzz"))
        self.assertIsNone(emoticon4.parse_key("abcd"))

    def test_parse_iv(self):
        self.assertEqual(emoticon4.parse_iv(IV.hex()), IV)
        self.assertIsNone(emoticon4.parse_iv("00"))

    def test_unpad(self):
        self.assertEqual(emoticon4.unpad(b"abc" + b"\x0d" * 13), b"abc")
        self.assertIsNone(emoticon4.unpad(b"abc"))
        self.assertIsNone(emoticon4.unpad(b"a" * 15 + b"\x00"))

    def test_decrypts_and_checks_md5(self):
        md5 = hashlib.md5(GIF).hexdigest()
        self.assertEqual(
            emoticon4.decrypt_sticker(encrypt(GIF), KEY, IV, md5),
            (GIF, ".gif"),
        )

    def test_wrong_key_or_md5_fails(self):
        md5 = hashlib.md5(GIF).hexdigest()
        self.assertIsNone(
            emoticon4.decrypt_sticker(encrypt(GIF), KEY, IV, "0" * 32)
        )
        self.assertIsNone(
            emoticon4.decrypt_sticker(encrypt(GIF), b"\x01" * 16, IV, md5)
        )

    def test_cache_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            self.assertIsNone(emoticon4.load_cached(work, "acct"))
            emoticon4.save_cached(work, "acct", KEY, IV)
            self.assertEqual(emoticon4.load_cached(work, "acct"), (KEY, IV))
            self.assertIsNone(emoticon4.load_cached(work, "other"))


class ResolverOfflineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "account"
        self.export = Path(self.tmp.name) / "export"
        self.media = self.export / "conversations" / "c_x" / "media"

    def tearDown(self):
        self.tmp.cleanup()

    def _touch(self, rel: str, data: bytes) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _run(self, md5: str, resolver: MediaResolver4) -> Attachment:
        raw = RawMessage(
            local_id=1, server_id=2, type=47, sub_type=8, is_sender=0,
            create_time=1756000000, content="", compress=None, extra=None,
            shard="message_0.db",
        )
        attachment = Attachment(kind="sticker", detail=md5)
        message = Message(
            id="m1", conversation_id="c_x", seq=1, server_id=2,
            sender={"username": "wxid_a"}, type="sticker", raw_type=47,
            created_at="2025-08-24T00:00:00+08:00",
            attachments=[attachment],
            raw={"md5": md5},
        )
        resolver.resolve(message, raw, self.media)
        return attachment

    def test_offline_key_decrypts_cache(self):
        md5 = hashlib.md5(GIF).hexdigest()
        self._touch(f"cache/2026-11/Emoticon/{md5[:2]}/{md5}", encrypt(GIF))
        resolver = MediaResolver4(
            self.root, self.export, schema=None, emoticon_key=KEY,
        )
        attachment = self._run(md5, resolver)
        self.assertEqual(attachment.status, "ok")
        self.assertEqual(attachment.detail, "本地缓存离线解密")
        self.assertEqual((self.export / attachment.path).read_bytes(), GIF)

    def test_without_key_keeps_encrypted_cache(self):
        md5 = hashlib.md5(GIF).hexdigest()
        encrypted = encrypt(GIF)
        self._touch(f"cache/2026-11/Emoticon/{md5[:2]}/{md5}", encrypted)
        resolver = MediaResolver4(self.root, self.export, schema=None)
        attachment = self._run(md5, resolver)
        self.assertEqual(attachment.status, "unresolved")
        self.assertEqual(attachment.status_reason, "encrypted_cache")
        self.assertEqual(
            (self.export / attachment.path).read_bytes(), encrypted
        )

    def test_wrong_key_keeps_encrypted_cache(self):
        md5 = hashlib.md5(GIF).hexdigest()
        self._touch(f"cache/2026-11/Emoticon/{md5[:2]}/{md5}", encrypt(GIF))
        resolver = MediaResolver4(
            self.root, self.export, schema=None, emoticon_key=b"\x02" * 16,
        )
        attachment = self._run(md5, resolver)
        self.assertEqual(attachment.status, "unresolved")
        self.assertEqual(attachment.status_reason, "encrypted_cache")


if __name__ == "__main__":
    unittest.main()
