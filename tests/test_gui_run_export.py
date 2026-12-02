"""Functional checks for the M4 GUI task wrapper ``tasks.run_export``.

These use a fake schema / account (no real WeChat databases) to exercise the
wiring: conversation filtering by ``selected_ids``, resolver + Exporter
construction, ``write_preview``, ``schema.close()`` in the finally block, and
propagation of the cancel event into ``Exporter.run``'s ``cancel_check``.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.gui.context import ExportConfig, GuiContext, KeyResult  # noqa: E402
from wxexport.gui.tasks import core as tasks  # noqa: E402
from wxexport.model.entities import Conversation  # noqa: E402


class FakePage:
    def update(self, *args, **kwargs):
        pass

    def run_task(self, coro):
        coro.close()
        return SimpleNamespace()


class FakeAccount:
    wxid = "wxid_x"
    version = "3.x"
    root = Path("C:/x")
    client_version = "3.9.0"
    self_username = "wxid_x"


class FakeSchema:
    """Schema that yields no messages but satisfies Exporter's surface."""

    def contacts(self):
        return {}

    def iter_messages(self, username, since):
        return iter([])

    def close(self):
        pass


def _make_ctx(tmp: Path) -> GuiContext:
    ctx = GuiContext(
        page=FakePage(), wechat_root=Path("C:/x"), work_dir=tmp / "work"
    )
    ctx.key = KeyResult(ok=True, mode="memory3", message="ok")
    ctx.selected = FakeAccount()
    ctx.config = ExportConfig(out_dir=tmp / "out")
    ctx.schema = FakeSchema()
    return ctx


class RunExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_filters_by_selected_ids_and_writes_outputs(self):
        ctx = _make_ctx(self.tmp)
        c1 = Conversation(id="c1", username="wxid_a", name="A",
                          kind="private", message_count=0)
        c2 = Conversation(id="c2", username="wxid_b", name="B",
                          kind="private", message_count=0)
        ctx.conversations = [c1, c2]
        ctx.selected_ids = {"c1"}

        manifest = self._run(ctx)

        self.assertEqual([c["id"] for c in manifest["conversations"]], ["c1"])
        out = ctx.config.out_dir
        self.assertTrue((out / "index.json").exists())
        self.assertTrue((out / "manifest.json").exists())
        self.assertTrue((out / "index.html").exists())
        self.assertTrue((out / "conversations" / "c1" / "messages.jsonl").exists())
        self.assertFalse((out / "conversations" / "c2").exists())
        self.assertFalse(ctx.run_state.cancelled)

    def test_cancel_event_stops_export(self):
        ctx = _make_ctx(self.tmp)
        ctx.conversations = [
            Conversation(id="c1", username="u", name="A",
                         kind="private", message_count=0)
        ]
        ctx.selected_ids = {"c1"}
        ctx.run_state.cancel_event.set()

        manifest = self._run(ctx)

        self.assertTrue(ctx.run_state.cancelled)
        self.assertEqual(manifest["conversations"], [])

    def test_json_format_creates_single_file_bundle(self):
        ctx = _make_ctx(self.tmp)
        ctx.config.format = "json"
        ctx.conversations = [
            Conversation(id="c1", username="wxid_a", name="A",
                         kind="private", message_count=0)
        ]
        ctx.selected_ids = {"c1"}

        self._run(ctx)

        out = ctx.config.out_dir
        self.assertTrue((out / "export.json").exists())
        bundle = json.loads((out / "export.json").read_text("utf-8"))
        self.assertEqual([c["id"] for c in bundle["conversations"]], ["c1"])
        # JSONL is kept so the HTML preview still works
        self.assertTrue((out / "conversations" / "c1" / "messages.jsonl").exists())

    def test_jsonl_format_does_not_create_bundle(self):
        ctx = _make_ctx(self.tmp)
        # default ExportConfig.format == "jsonl"
        ctx.conversations = [
            Conversation(id="c1", username="wxid_a", name="A",
                         kind="private", message_count=0)
        ]
        ctx.selected_ids = {"c1"}

        self._run(ctx)

        self.assertFalse((ctx.config.out_dir / "export.json").exists())

    def _run(self, ctx):
        import asyncio
        return asyncio.run(tasks.run_export(ctx))


class BundleTest(unittest.TestCase):
    """Direct unit checks for ``tasks._write_bundle`` against a fake export dir."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def _seed(self) -> Path:
        out = self.tmp / "out"
        (out / "conversations" / "c1").mkdir(parents=True)
        (out / "conversations" / "c2").mkdir(parents=True)
        (out / "index.json").write_text(json.dumps({
            "schema": "v1",
            "conversations": [
                {"id": "c1", "name": "A"},
                {"id": "c2", "name": "B"},
            ],
        }, ensure_ascii=False), "utf-8")
        (out / "manifest.json").write_text(json.dumps({
            "schema": "v1",
            "generated_at": "2026-01-01T00:00:00",
            "account": {"wxid": "wxid_x"},
        }, ensure_ascii=False), "utf-8")
        (out / "conversations" / "c1" / "conversation.json").write_text(
            json.dumps({"id": "c1", "name": "A", "message_count": 2},
                       ensure_ascii=False), "utf-8")
        (out / "conversations" / "c1" / "messages.jsonl").write_text(
            json.dumps({"seq": 1, "content": "hi"}, ensure_ascii=False) + "\n"
            "not-json\n"  # corrupt line must be skipped, not abort the bundle
            + json.dumps({"seq": 2, "content": "yo"}, ensure_ascii=False) + "\n",
            "utf-8")
        # c2 intentionally has no messages.jsonl
        return out

    def test_merges_messages_and_skips_corrupt_lines(self):
        out = self._seed()
        tasks._write_bundle(out)

        bundle = json.loads((out / "export.json").read_text("utf-8"))
        self.assertEqual(bundle["schema"], "v1")
        self.assertEqual(bundle["account"]["wxid"], "wxid_x")
        self.assertEqual([c["id"] for c in bundle["conversations"]], ["c1", "c2"])

        c1 = bundle["conversations"][0]
        self.assertEqual(c1["name"], "A")
        self.assertEqual(c1["message_count"], 2)  # from conversation.json meta
        self.assertEqual([m["content"] for m in c1["messages"]], ["hi", "yo"])
        self.assertEqual(bundle["conversations"][1]["messages"], [])

    def test_missing_index_is_noop(self):
        out = self.tmp / "empty"
        out.mkdir()
        tasks._write_bundle(out)
        self.assertFalse((out / "export.json").exists())


if __name__ == "__main__":
    unittest.main()
