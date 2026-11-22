from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.cli import (
    _export_result,
    _filter_conversations,
    _print_reason_summary,
    build_parser,
)
from wxexport.model.entities import Conversation


class ExportResultTest(unittest.TestCase):
    def test_flattens_manifest_and_keeps_reason_stats(self):
        manifest = {
            "account": {"wxid": "wxid_a", "client_version": "4.2.0.53"},
            "generated_at": "2026-11-22T10:00:00+08:00",
            "stats": {
                "conversations": 3,
                "messages": 42,
                "attachments_ok": 7,
                "attachments_unresolved": 5,
                "attachments_unresolved_by_reason": {
                    "encrypted_cache": 4, "not_downloaded": 1,
                },
                "attachments_partial_by_reason": {"thumb_only": 2},
            },
        }
        result = _export_result(Path("out"), manifest)
        self.assertEqual(result["export_dir"], "out")
        self.assertEqual(result["account"]["wxid"], "wxid_a")
        self.assertEqual(result["conversations"], 3)
        self.assertEqual(result["messages"], 42)
        self.assertEqual(result["attachments_ok"], 7)
        self.assertEqual(result["attachments_unresolved"], 5)
        self.assertEqual(
            result["attachments_unresolved_by_reason"],
            {"encrypted_cache": 4, "not_downloaded": 1},
        )
        self.assertEqual(
            result["attachments_partial_by_reason"], {"thumb_only": 2}
        )

    def test_missing_stats_fall_back_to_empty(self):
        result = _export_result(Path("out"), {})
        self.assertEqual(result["conversations"], 0)
        self.assertEqual(result["attachments_unresolved_by_reason"], {})
        self.assertEqual(result["attachments_partial_by_reason"], {})

    def test_parser_accepts_json_flag(self):
        args = build_parser().parse_args(["export", "--json"])
        self.assertTrue(args.json)

    def test_parser_accepts_no_official_flag(self):
        args = build_parser().parse_args(["export", "--no-official"])
        self.assertTrue(args.no_official)


class ConversationFilterTest(unittest.TestCase):
    def setUp(self):
        self.items = [
            Conversation(id="c1", username="wxid_a", name="张三", kind="private"),
            Conversation(id="c2", username="123@chatroom", name="测试群", kind="group"),
            Conversation(id="c3", username="gh_abc", name="公众号", kind="official"),
        ]

    def test_no_official_removes_only_official(self):
        result = _filter_conversations(self.items, None, True)
        self.assertEqual([c.id for c in result], ["c1", "c2"])

    def test_only_chat_matches_name_username_and_id(self):
        self.assertEqual(
            [c.id for c in _filter_conversations(self.items, "测试群", False)],
            ["c2"],
        )
        self.assertEqual(
            [c.id for c in _filter_conversations(self.items, "GH_ABC", False)],
            ["c3"],
        )
        self.assertEqual(
            [c.id for c in _filter_conversations(self.items, "c1", False)],
            ["c1"],
        )

    def test_no_official_applies_before_only_chat(self):
        result = _filter_conversations(self.items, "公众号", True)
        self.assertEqual(result, [])


class ReasonSummaryTest(unittest.TestCase):
    def test_prints_sorted_reasons(self):
        result = {
            "attachments_unresolved_by_reason": {
                "not_downloaded": 1, "encrypted_cache": 4,
            },
            "attachments_partial_by_reason": {"thumb_only": 2},
        }
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _print_reason_summary(result)
        text = buf.getvalue()
        self.assertIn("失败", text)
        self.assertIn("encrypted_cache: 4", text)
        self.assertLess(
            text.index("encrypted_cache: 4"), text.index("not_downloaded: 1")
        )
        self.assertIn("部分完成", text)
        self.assertIn("thumb_only: 2", text)

    def test_silent_without_reasons(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _print_reason_summary({})
        self.assertEqual(buf.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
