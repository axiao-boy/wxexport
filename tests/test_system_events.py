from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.model.entities import Conversation
from wxexport.model.normalizer import normalize
from wxexport.schema.wechat3 import RawMessage

CONV = Conversation(
    id="c_group", username="123@chatroom", name="测试群", kind="group"
)


def _raw(content: str, sub_type: int = 0, raw_type: int = 10000) -> RawMessage:
    return RawMessage(
        local_id=1, server_id=2, type=raw_type, sub_type=sub_type,
        is_sender=0, create_time=1756000000, content=content,
        compress=None, extra=None, shard="message_0.db",
    )


def _normalize(content: str, sub_type: int = 0):
    return normalize(_raw(content, sub_type), CONV, {}, "wxid_me", 1)


class SystemEventTest(unittest.TestCase):
    def test_group_name_change_with_ascii_quotes(self):
        msg = _normalize('"张三"修改群名为"新群名"')
        self.assertEqual(msg.raw["system"], "group_name_change")
        event = msg.raw["system_event"]
        self.assertEqual(event["actor"], "张三")
        self.assertEqual(event["new_name"], "新群名")

    def test_group_name_change_with_chinese_quotes_and_prefix(self):
        msg = _normalize('“张三”修改群名为“新群名”')
        event = msg.raw["system_event"]
        self.assertEqual(event["actor"], "张三")
        self.assertEqual(event["new_name"], "新群名")

    def test_member_nickname_change(self):
        msg = _normalize('"张三"修改群昵称为"小张"')
        self.assertEqual(msg.raw["system"], "member_nickname_change")
        event = msg.raw["system_event"]
        self.assertEqual(event["actor"], "张三")
        self.assertEqual(event["new_name"], "小张")

    def test_member_nickname_change_alt_wording(self):
        msg = _normalize("张三将群昵称修改为小张")
        event = msg.raw["system_event"]
        self.assertEqual(event["actor"], "张三")
        self.assertEqual(event["new_name"], "小张")

    def test_revoke_marks_original_unavailable(self):
        xml = (
            '<sysmsg type="revoke"><revokemsg>'
            "<session>123@chatroom</session>"
            "<newmsgid>987654321</newmsgid>"
            "<replacemsg>你撤回了一条消息</replacemsg>"
            "</revokemsg></sysmsg>"
        )
        msg = _normalize(xml)
        self.assertEqual(msg.raw["system"], "revoke")
        event = msg.raw["system_event"]
        self.assertFalse(event["original_available"])
        self.assertEqual(event["revoked_message_id"], "987654321")
        self.assertEqual(event["session"], "123@chatroom")
        self.assertIn("不保留", event["note"])

    def test_revoke_text_only(self):
        msg = _normalize('"张三"撤回了一条消息')
        self.assertEqual(msg.raw["system"], "revoke")
        self.assertFalse(msg.raw["system_event"]["original_available"])

    def test_edit_marks_original_unavailable(self):
        msg = _normalize("<sysmsg type='edit'><content>编辑了消息</content></sysmsg>")
        self.assertEqual(msg.raw["system"], "edit")
        self.assertFalse(msg.raw["system_event"]["original_available"])

    def test_invite_subtype_unchanged(self):
        msg = _normalize("张三邀请李四加入了群聊", sub_type=5)
        self.assertEqual(msg.raw["system"], "invite")
        self.assertNotIn("system_event", msg.raw)

    def test_plain_text_is_not_system(self):
        msg = normalize(_raw("修改群名为测试", raw_type=1), CONV, {}, "wxid_me", 1)
        self.assertEqual(msg.type, "text")
        self.assertNotIn("system", msg.raw)


if __name__ == "__main__":
    unittest.main()
