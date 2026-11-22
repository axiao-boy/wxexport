from __future__ import annotations

import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.media.resolver4 import MediaResolver4
from wxexport.model.entities import Attachment, Message
from wxexport.schema.wechat3 import RawMessage

MD5 = "337ba97c8dfee800fa6b88e624edd205"
GIF = b"GIF89a" + b"\x00" * 40
ENCRYPTED = b"\xaa" * 64


class StickerResolverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "account"
        self.export = Path(self.tmp.name) / "export"
        self.media = self.export / "conversations" / "c_x" / "media"
        self.resolver = MediaResolver4(self.root, self.export, schema=None)

    def tearDown(self):
        self.tmp.cleanup()

    def _touch(self, rel: str, data: bytes) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _run(self, md5: str = MD5, extra_raw: dict | None = None) -> Attachment:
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
            raw={"md5": md5, **(extra_raw or {})},
        )
        self.resolver.resolve(message, raw, self.media)
        return attachment

    def test_persist_plaintext_is_exported(self):
        self._touch(f"business/emoticon/Persist/33/{MD5}", GIF)
        attachment = self._run()
        self.assertEqual(attachment.status, "ok")
        self.assertEqual((self.export / attachment.path).read_bytes(), GIF)

    def test_cache_plaintext_is_exported(self):
        self._touch(f"cache/2026-11/Emoticon/33/{MD5}", GIF)
        attachment = self._run()
        self.assertEqual(attachment.status, "ok")
        self.assertEqual((self.export / attachment.path).read_bytes(), GIF)

    def test_thumb_only_is_partial(self):
        self._touch(f"business/emoticon/Thumb/33/{MD5}.thumb", GIF)
        attachment = self._run()
        self.assertEqual(attachment.status, "partial")
        self.assertEqual(attachment.status_reason, "thumb_only")
        self.assertIn("缩略图", attachment.detail)

    def test_encrypted_cache_keeps_raw_data(self):
        self._touch(f"cache/2026-11/Emoticon/33/{MD5}", ENCRYPTED)
        attachment = self._run()
        self.assertEqual(attachment.status, "unresolved")
        self.assertEqual(attachment.status_reason, "encrypted_cache")
        self.assertIn("加密", attachment.detail)
        self.assertEqual((self.export / attachment.path).read_bytes(), ENCRYPTED)

    def test_missing_cache_marks_not_downloaded(self):
        attachment = self._run()
        self.assertEqual(attachment.status, "unresolved")
        self.assertEqual(attachment.status_reason, "not_downloaded")

    def test_download_failure_marks_download_failed(self):
        md5 = hashlib.md5(b"missing sticker").hexdigest()
        self.resolver = MediaResolver4(
            self.root, self.export, schema=None, download_stickers=True,
        )
        with mock.patch(
                "wxexport.media.resolver4.urlopen",
                side_effect=OSError("offline")), mock.patch(
                "wxexport.media.resolver4.memory_sticker_urls",
                return_value={}):
            attachment = self._run(md5, {
                "cdn_url": "https://example.com/sticker",
            })
        self.assertEqual(attachment.status, "unresolved")
        self.assertEqual(attachment.status_reason, "download_failed")

    def test_reason_stats_are_counted(self):
        self._touch(f"cache/2026-11/Emoticon/33/{MD5}", ENCRYPTED)
        self._run()
        self.assertEqual(self.resolver.stats["unresolved"], 1)
        self.assertEqual(
            self.resolver.reason_stats["unresolved"].get("encrypted_cache"), 1
        )

    def test_attachment_json_keeps_reason(self):
        attachment = Attachment(
            kind="sticker", status="unresolved",
            status_reason="encrypted_cache",
        )
        self.assertEqual(attachment.to_json()["status_reason"], "encrypted_cache")

    def test_cdn_url_downloads_and_validates_plaintext(self):
        md5 = hashlib.md5(GIF).hexdigest()
        self.resolver = MediaResolver4(
            self.root, self.export, schema=None, download_stickers=True,
        )
        with mock.patch(
                "wxexport.media.resolver4.urlopen",
                return_value=io.BytesIO(GIF)) as opened:
            attachment = self._run(md5, {
                "cdn_url": "https://example.com/sticker",
                "size": len(GIF),
            })
        self.assertEqual(attachment.status, "ok")
        self.assertEqual(attachment.original, f"cdn:{md5}")
        self.assertEqual((self.export / attachment.path).read_bytes(), GIF)
        opened.assert_called_once()

    def test_memory_supplies_cdn_url_when_xml_has_none(self):
        md5 = hashlib.md5(GIF).hexdigest()
        self.resolver = MediaResolver4(
            self.root, self.export, schema=None, download_stickers=True,
        )
        with mock.patch(
                "wxexport.media.resolver4.memory_sticker_urls",
                return_value={md5: ["https://example.com/sticker"]}), mock.patch(
                "wxexport.media.resolver4.urlopen",
                return_value=io.BytesIO(GIF)):
            attachment = self._run(md5, {"size": len(GIF)})
        self.assertEqual(attachment.status, "ok")
        self.assertEqual((self.export / attachment.path).read_bytes(), GIF)

    def test_md5_mismatch_keeps_encrypted_cache(self):
        md5 = hashlib.md5(b"expected sticker").hexdigest()
        self._touch(f"cache/2026-11/Emoticon/{md5[:2]}/{md5}", ENCRYPTED)
        self.resolver = MediaResolver4(
            self.root, self.export, schema=None, download_stickers=True,
        )
        with mock.patch(
                "wxexport.media.resolver4.urlopen",
                return_value=io.BytesIO(GIF)), mock.patch(
                "wxexport.media.resolver4.memory_sticker_urls",
                return_value={}):
            attachment = self._run(md5, {
                "cdn_url": "https://example.com/sticker",
            })
        self.assertEqual(attachment.status, "unresolved")
        self.assertEqual((self.export / attachment.path).read_bytes(), ENCRYPTED)


if __name__ == "__main__":
    unittest.main()
