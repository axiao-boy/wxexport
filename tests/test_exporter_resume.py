from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.export.exporter import Exporter
from wxexport.model.entities import Conversation
from wxexport.schema.wechat3 import RawMessage

TS = "2025-01-01T00:00:00+00:00"
TS_INT = int(datetime.fromisoformat(TS).timestamp())


class FakeSchema:
    def __init__(self, messages=None):
        self.messages = messages or []

    def contacts(self):
        return {}

    def iter_messages(self, username, since):
        return [
            m for m in self.messages
            if since is None or m.create_time >= since
        ]


class FakeAccount:
    wxid = "wxid_test"
    self_username = "wxid_test"
    root = Path(".")
    client_version = "3.9.0"


class FakeResolver:
    stats = {"saved": 0, "unresolved": 0, "skipped": 0}
    reason_stats = {"unresolved": {}, "partial": {}}

    def resolve(self, *args, **kwargs):
        pass


class CountingExporter(Exporter):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.scan_calls = 0

    def _scan_all(self, path):
        self.scan_calls += 1
        return super()._scan_all(path)


class ResumePointTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.messages = self.root / "messages.jsonl"
        self.exporter = CountingExporter(
            FakeAccount(), FakeSchema(), self.root, FakeResolver(),
            self.root / "state.json", incremental=True,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, items):
        with self.messages.open("w", encoding="utf-8") as fh:
            for local_id, created_at in items:
                fh.write(json.dumps({
                    "created_at": created_at,
                    "raw": {"local_id": local_id},
                }, ensure_ascii=False) + "\n")

    def _state(self, count, local_id, created_at):
        self.exporter.state = {"conversations": {"c1": {
            "count": count,
            "last_time": int(datetime.fromisoformat(created_at).timestamp()),
            "last_local_id": local_id,
        }}}

    def test_fast_path_uses_state_without_scanning(self):
        self._write([(1, TS), (2, TS)])
        self._state(2, 2, TS)
        self.assertEqual(
            self.exporter._resume_point(self.messages, "c1"),
            (2, TS_INT, 2),
        )
        self.assertEqual(self.exporter.scan_calls, 0)

    def test_missing_state_falls_back_to_full_scan(self):
        self._write([(1, TS), (2, TS)])
        self.exporter.state = {"conversations": {}}
        self.assertEqual(
            self.exporter._resume_point(self.messages, "c1"),
            (2, TS_INT, 2),
        )
        self.assertEqual(self.exporter.scan_calls, 1)

    def test_old_state_without_local_id_falls_back(self):
        self._write([(1, TS), (2, TS)])
        self.exporter.state = {"conversations": {"c1": {
            "count": 2, "last_time": TS_INT,
        }}}
        self.assertEqual(
            self.exporter._resume_point(self.messages, "c1"),
            (2, TS_INT, 2),
        )
        self.assertEqual(self.exporter.scan_calls, 1)

    def test_tail_mismatch_falls_back(self):
        self._write([(1, TS), (2, TS)])
        self._state(1, 1, TS)
        self.assertEqual(
            self.exporter._resume_point(self.messages, "c1"),
            (2, TS_INT, 2),
        )
        self.assertEqual(self.exporter.scan_calls, 1)

    def test_incomplete_tail_is_truncated_before_fast_path(self):
        self._write([(1, TS), (2, TS)])
        with self.messages.open("ab") as fh:
            fh.write(b'{"created_at": "2025-')
        self._state(2, 2, TS)
        self.assertEqual(
            self.exporter._resume_point(self.messages, "c1"),
            (2, TS_INT, 2),
        )
        self.assertEqual(self.exporter.scan_calls, 0)
        lines = self.messages.read_bytes().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(self.messages.read_bytes().endswith(b"\n"))
        self.assertEqual(json.loads(lines[-1])["raw"]["local_id"], 2)

    def test_long_last_line_is_read_across_chunks(self):
        with self.messages.open("w", encoding="utf-8") as fh:
            for local_id in (1, 2, 3):
                fh.write(json.dumps({
                    "created_at": TS,
                    "text": "x" * 200_000 if local_id == 3 else "short",
                    "raw": {"local_id": local_id},
                }, ensure_ascii=False) + "\n")
        self._state(3, 3, TS)
        self.assertEqual(
            self.exporter._resume_point(self.messages, "c1"),
            (3, TS_INT, 3),
        )
        self.assertEqual(self.exporter.scan_calls, 0)

    def test_empty_file_returns_zero(self):
        self.messages.write_bytes(b"")
        self.assertEqual(
            self.exporter._resume_point(self.messages, "c1"),
            (0, None, None),
        )
        self.assertEqual(self.exporter.scan_calls, 0)

    def test_second_export_reuses_state(self):
        raw = RawMessage(
            local_id=7, server_id=8, type=1, sub_type=0, is_sender=0,
            create_time=TS_INT, content="hello", compress=None, extra=None,
            shard="message_0.db",
        )
        conv = Conversation(
            id="c1", username="wxid_a", name="A", kind="private",
            last_time=TS_INT,
        )
        schema = FakeSchema([raw])
        export_root = self.root / "export"
        state_path = self.root / "state.json"

        first = CountingExporter(
            FakeAccount(), schema, export_root, FakeResolver(),
            state_path, incremental=True,
        )
        self.assertEqual(first._export_conversation(conv), 1)
        first._save_state()

        second = CountingExporter(
            FakeAccount(), schema, export_root, FakeResolver(),
            state_path, incremental=True,
        )
        self.assertEqual(second._export_conversation(conv), 1)
        self.assertEqual(second.scan_calls, 0)
        lines = (export_root / "conversations" / "c1" / "messages.jsonl")
        self.assertEqual(len(lines.read_text("utf-8").splitlines()), 1)
        entry = second.state["conversations"]["c1"]
        self.assertEqual(entry["count"], 1)
        self.assertEqual(entry["last_local_id"], 7)


class CancelTest(unittest.TestCase):
    """The optional ``cancel_check`` hook added for the GUI (§5.2/§6)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.msgs = [
            RawMessage(
                local_id=i + 1, server_id=i + 1, type=1, sub_type=0,
                is_sender=0, create_time=TS_INT + i, content=f"m{i}",
                compress=None, extra=None, shard="message_0.db",
            )
            for i in range(5)
        ]

    def tearDown(self):
        self.tmp.cleanup()

    def _conv(self, cid: str, username: str, name: str) -> Conversation:
        return Conversation(
            id=cid, username=username, name=name, kind="private",
            last_time=TS_INT, message_count=5,
        )

    def _exporter(self, incremental: bool) -> Exporter:
        return CountingExporter(
            FakeAccount(), FakeSchema(self.msgs), self.root, FakeResolver(),
            self.root / "state.json", incremental=incremental,
        )

    def test_cancel_between_conversations(self):
        convs = [self._conv("c1", "wxid_a", "A"),
                 self._conv("c2", "wxid_b", "B")]
        cancel = {"flag": False}

        def progress(index, total, conv, count):
            # Request a stop once the first conversation finishes.
            cancel["flag"] = True

        exp = self._exporter(incremental=False)
        manifest = exp.run(convs, progress=progress,
                           cancel_check=lambda: cancel["flag"])
        self.assertTrue(exp.cancelled)
        self.assertEqual([c["id"] for c in manifest["conversations"]], ["c1"])
        # The conversation started after cancellation is never written.
        self.assertFalse((self.root / "conversations" / "c2").exists())
        index = json.loads((self.root / "index.json").read_text("utf-8"))
        self.assertEqual([c["id"] for c in index["conversations"]], ["c1"])

    def test_cancel_mid_conversation_is_resumable(self):
        conv = self._conv("c1", "wxid_a", "A")
        # Call order for one conversation: conv-top check, then one check per
        # message. Cancel on the 6th call → the first 4 messages are written,
        # the 5th is skipped.
        calls = {"n": 0}

        def cc():
            calls["n"] += 1
            return calls["n"] >= 6

        exp = self._exporter(incremental=True)
        exp.run([conv], cancel_check=cc)
        self.assertTrue(exp.cancelled)
        path = self.root / "conversations" / "c1" / "messages.jsonl"
        written = path.read_text("utf-8").splitlines()
        self.assertEqual(len(written), 4)

        # Resuming finishes the conversation without duplicating lines.
        resumed = self._exporter(incremental=True)
        resumed.run([conv])
        self.assertFalse(resumed.cancelled)
        lines = path.read_text("utf-8").splitlines()
        self.assertEqual(len(lines), 5)
        ids = [json.loads(l)["raw"]["local_id"] for l in lines]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
