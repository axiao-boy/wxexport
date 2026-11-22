from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.key.memory4 import version_note
from wxexport.ops.pipeline import detect_current_accounts
from wxexport.source.discovery import Account, choose_account, discover


class CliInteractionTest(unittest.TestCase):
    def test_choose_account_marks_current(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_a = Path(tmp) / "message_0.db"
            db_b = Path(tmp) / "message_0.db"
            db_a.write_bytes(b"a" * 10)
            db_b.write_bytes(b"b" * 20)
            accounts = [
                Account("wxid_a", Path(tmp) / "a", "4.x", [db_a]),
                Account("wxid_b", Path(tmp) / "b", "4.x", [db_b]),
            ]
            output = io.StringIO()
            with mock.patch("builtins.input", return_value="2"):
                with redirect_stdout(output):
                    chosen = choose_account(accounts, {"wxid_b"})
        text = output.getvalue()
        self.assertEqual(chosen.wxid, "wxid_b")
        self.assertIn("[当前登录]", text)
        self.assertIn("wxid_b", text)

    def test_detect_current_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root_a = Path(tmp) / "a"
            root_b = Path(tmp) / "b"
            accounts = [
                Account("wxid_a", root_a, "4.x"),
                Account("wxid_b", root_b, "4.x"),
            ]
            fake = {root_b: {"db_storage/message/message_0.db": {}}}
            with mock.patch(
                "wxexport.key.memory4.capture_keys_multi", return_value=fake
            ):
                current = detect_current_accounts(accounts)
        self.assertEqual(current, {"wxid_b"})

    def test_detect_current_accounts_no_4x(self):
        accounts = [Account("wxid_a", Path("."), "3.x")]
        self.assertEqual(detect_current_accounts(accounts), set())

    def test_discover_assigns_4x_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            msg = root / "wxid_x_ab20" / "db_storage" / "message" / "message_0.db"
            msg.parent.mkdir(parents=True)
            msg.write_bytes(b"x" * 32)
            with mock.patch(
                "wxexport.source.discovery.client_version4",
                return_value="4.2.0.53",
            ), mock.patch(
                "wxexport.source.discovery.client_version",
                return_value="3.9.0.0",
            ):
                accounts = discover(root)
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0].version, "4.x")
        self.assertEqual(accounts[0].client_version, "4.2.0.53")

    def test_version_note(self):
        self.assertEqual(version_note("4.2.0.53"), "")
        self.assertIn("4.3.0.1", version_note("4.3.0.1"))
        self.assertEqual(version_note(None), "")


if __name__ == "__main__":
    unittest.main()
