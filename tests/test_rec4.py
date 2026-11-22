from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.media.resolver4 import MediaResolver4
from wxexport.model.entities import Conversation, Message
from wxexport.schema.wechat3 import RawMessage

CREATED = 1756000000
TALKER = "123@chatroom"
XOR = 0x62
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 100
PDF = b"%PDF-1.4\n%test\n"
MP4 = b"\x00\x00\x00\x20ftypisom" + b"\x00" * 40


def xor(data: bytes) -> bytes:
    return bytes(b ^ XOR for b in data)


class RecResolverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "account"
        self.export = Path(self.tmp.name) / "export"
        self.media = self.export / "conversations" / "c_x" / "media"
        talker_md5 = hashlib.md5(TALKER.encode("utf-8")).hexdigest()
        self.rec = (self.root / "msg" / "attach" / talker_md5
                    / "2026-08" / "Rec" / "abcdef0123456789")
        self.resolver = MediaResolver4(self.root, self.export, schema=None)
        self.conv = Conversation(id="c_x", username=TALKER, name="群",
                                 kind="group")

    def tearDown(self):
        self.tmp.cleanup()

    def _touch(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        os.utime(path, (CREATED, CREATED))

    def _visit_all(self) -> None:
        for path in self.rec.rglob("*"):
            os.utime(path, (CREATED, CREATED))

    def _run(self) -> Message:
        raw = RawMessage(
            local_id=1, server_id=2, type=49, sub_type=19, is_sender=0,
            create_time=CREATED,
            content='<msg><appmsg><type>19</type><recorditem>'
                    '<recordinfo><datalist count="4"></datalist></recordinfo>'
                    '</recorditem></appmsg></msg>',
            compress=None, extra=None, shard="message_0.db",
        )
        message = Message(
            id="m1", conversation_id="c_x", seq=1, server_id=2,
            sender={"username": "wxid_a"}, type="forward", raw_type=49,
            created_at="2025-08-24T00:00:00+08:00",
        )
        self.resolver.resolve(message, raw, self.media, self.conv)
        return message

    def test_forward_images_files_videos(self):
        self._touch(self.rec / "Img" / "0_W", xor(JPEG))
        self._touch(self.rec / "Img" / "0_t_W", xor(JPEG))
        self._touch(self.rec / "F" / "1" / "a.pdf", PDF)
        self._touch(self.rec / "V" / "2.mp4", MP4)
        self._touch(self.rec / "Dat" / "3" / "3", b"<p>hi</p>")
        self._visit_all()

        message = self._run()
        kinds = sorted(a.kind for a in message.attachments)
        self.assertEqual(kinds, ["file", "image", "video"])
        image = next(a for a in message.attachments if a.kind == "image")
        self.assertEqual(image.status, "ok")
        saved = (self.export / image.path).read_bytes()
        self.assertEqual(saved, JPEG)
        self.assertEqual(self.resolver.stats["saved"], 3)

    def test_thumbnail_only_is_partial(self):
        self._touch(self.rec / "Img" / "0_t_W", xor(JPEG))
        self._touch(self.rec / "Img" / "1_W", xor(JPEG))
        self._visit_all()
        message = self._run()
        statuses = {a.detail: a.status for a in message.attachments}
        self.assertEqual(statuses["转发记录图片 #1（仅缩略图）"], "partial")
        self.assertEqual(statuses["转发记录图片 #2"], "ok")

    def test_unmatched_folder_is_ignored(self):
        self._touch(self.rec / "Img" / "0_W", xor(JPEG))
        self._visit_all()
        old = CREATED - 86400 * 30
        for path in self.rec.rglob("*"):
            os.utime(path, (old, old))
        self.resolver._rec_cache.clear()
        message = self._run()
        self.assertEqual(message.attachments, [])


if __name__ == "__main__":
    unittest.main()
