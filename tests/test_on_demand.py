from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.config import Settings
from wxexport.ops.pipeline import _base_key_rels, _select_shards
from wxexport.schema.wechat4 import Wechat4Schema
from wxexport.source.discovery import Account


class FindUsernamesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "wxid_self"
        self.plain = base / "plain"
        self.contact = self.root / "db_storage/contact/contact.db"
        self.session = self.root / "db_storage/session/session.db"
        self._make_contact()
        self._make_session()
        self.account = Account(
            wxid="wxid_self", root=self.root, version="4.x",
            contact_db=self.contact, session_db=self.session,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _plain(self, src: Path) -> Path:
        path = self.plain / src.relative_to(self.root)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def _make_contact(self):
        conn = sqlite3.connect(self._plain(self.contact))
        conn.execute(
            "CREATE TABLE contact (id INTEGER, username TEXT, "
            "nick_name TEXT, remark TEXT, alias TEXT)"
        )
        conn.execute(
            "INSERT INTO contact VALUES (1, 'wxid_friend', '张三', '老张', '')"
        )
        conn.commit()
        conn.close()

    def _make_session(self):
        conn = sqlite3.connect(self._plain(self.session))
        conn.execute(
            "CREATE TABLE SessionTable (username TEXT, summary TEXT, "
            "last_timestamp INTEGER)"
        )
        conn.execute("CREATE TABLE Name2Id (user_name TEXT)")
        conn.execute("INSERT INTO SessionTable VALUES ('wxid_friend', '', 0)")
        conn.commit()
        conn.close()

    def test_matches_display_name(self):
        schema = Wechat4Schema(self.account, self.plain)
        try:
            self.assertEqual(schema.find_usernames("老张"), ["wxid_friend"])
        finally:
            schema.close()

    def test_matches_username_and_conversation_id(self):
        from wxexport.model.entities import conversation_id

        schema = Wechat4Schema(self.account, self.plain)
        try:
            self.assertEqual(schema.find_usernames("wxid_friend"), ["wxid_friend"])
            self.assertEqual(
                schema.find_usernames(conversation_id("wxid_friend")),
                ["wxid_friend"],
            )
        finally:
            schema.close()

    def test_unknown_returns_empty(self):
        schema = Wechat4Schema(self.account, self.plain)
        try:
            self.assertEqual(schema.find_usernames("不存在"), [])
        finally:
            schema.close()


class ShardSelectionTest(unittest.TestCase):
    def setUp(self):
        self.account = Account(wxid="wxid_a", root=Path("/acct"), version="4.x")
        self.keys = {
            "db_storage/contact/contact.db": {"aes": "00" * 32},
            "db_storage/message/message_0.db": {"aes": "00" * 32},
            "db_storage/message/message_1.db": {"aes": "00" * 32},
            "db_storage/message/message_fts.db": {"aes": "00" * 32},
        }

    def test_selects_only_shard_with_target(self):
        def scan(path, _key, _targets):
            return {"Msg_abc"} if path.name == "message_1.db" else set()

        selected, found = _select_shards(
            self.account, self.keys,
            ["db_storage/contact/contact.db"], {"Msg_abc"}, scan,
        )
        self.assertEqual(found, {"Msg_abc"})
        self.assertEqual(
            selected,
            {"db_storage/contact/contact.db",
             "db_storage/message/message_1.db"},
        )

    def test_missing_target_is_reported(self):
        def scan(_path, _key, _targets):
            return set()

        _selected, found = _select_shards(
            self.account, self.keys, [], {"Msg_missing"}, scan,
        )
        self.assertEqual(found, set())

    def test_base_includes_media_only_when_enabled(self):
        with_media = Settings(with_media=True)
        without = Settings(with_media=False)
        keys = {
            "db_storage/contact/contact.db": {},
            "db_storage/message/media_0.db": {},
            "db_storage/media/media_1.db": {},
        }
        self.assertIn(
            "db_storage/message/media_0.db", _base_key_rels(with_media, keys)
        )
        self.assertNotIn(
            "db_storage/message/media_0.db", _base_key_rels(without, keys)
        )


if __name__ == "__main__":
    unittest.main()
