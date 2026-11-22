from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.cli import _export_result, _print_reason_summary, build_parser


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
