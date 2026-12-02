"""Functional checks for the M4 GUI task wrapper ``tasks.run_export``.

These use a fake schema / account (no real WeChat databases) to exercise the
wiring: conversation filtering by ``selected_ids``, resolver + Exporter
construction, ``write_preview``, ``schema.close()`` in the finally block, and
propagation of the cancel event into ``Exporter.run``'s ``cancel_check``.
"""

from __future__ import annotations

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

    def _run(self, ctx):
        import asyncio
        return asyncio.run(tasks.run_export(ctx))


if __name__ == "__main__":
    unittest.main()
