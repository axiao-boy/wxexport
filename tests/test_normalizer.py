from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.model.entities import Conversation
from wxexport.model.normalizer import normalize
from wxexport.schema.wechat3 import RawMessage

CONV = Conversation(id="c_x", username="123@chatroom", name="群", kind="group")


def make(raw_type: int, sub_type: int, content: str) -> RawMessage:
    return RawMessage(
        local_id=1, server_id=2, type=raw_type, sub_type=sub_type,
        is_sender=0, create_time=1700000000, content=content,
        compress=None, extra=None, shard="MSG0.db",
    )


def norm(raw_type: int, sub_type: int, content: str):
    return normalize(make(raw_type, sub_type, content), CONV, {}, "wxid_self", 1)


class NormalizerTest(unittest.TestCase):
    def test_transfer_payinfo(self):
        xml = (
            "<msg><appmsg><title>微信转账</title><des>收到转账1000.00元</des>"
            "<type>2000</type><wcpayinfo><feedesc>￥1000.00</feedesc>"
            "<transcationid>tx1</transcationid><transferid>tf1</transferid>"
            "</wcpayinfo></appmsg></msg>"
        )
        msg = norm(49, 2000, xml)
        self.assertEqual(msg.type, "transfer")
        self.assertEqual(msg.raw["feedesc"], "￥1000.00")
        self.assertEqual(msg.raw["transaction_id"], "tx1")
        self.assertEqual(msg.raw["transfer_id"], "tf1")

    def test_solitaire(self):
        xml = "<msg><appmsg><title>#接龙 订餐</title><type>53</type></appmsg></msg>"
        msg = norm(49, 53, xml)
        self.assertEqual(msg.type, "solitaire")
        self.assertIn("接龙", msg.title)

    def test_app_sticker_uses_emoticonmd5(self):
        xml = (
            "<msg><appmsg><type>8</type><appattach>"
            "<emoticonmd5>abc123</emoticonmd5></appattach></appmsg></msg>"
        )
        msg = norm(49, 8, xml)
        self.assertEqual(msg.type, "sticker")
        self.assertEqual(msg.raw["md5"], "abc123")
        self.assertEqual(msg.attachments[0].kind, "sticker")

    def test_sticker_keeps_cdn_metadata(self):
        xml = (
            '<msg><emoji md5="abc123" len="17363" '
            'cdnurl="https://example.com/sticker?a=1&amp;b=2" /></msg>'
        )
        msg = norm(47, 0, xml)
        self.assertEqual(msg.raw["md5"], "abc123")
        self.assertEqual(msg.raw["size"], 17363)
        self.assertEqual(
            msg.raw["cdn_url"], "https://example.com/sticker?a=1&b=2"
        )

    def test_announcement_text(self):
        xml = (
            "<msg><appmsg><type>87</type>"
            "<textannouncement>明天停电</textannouncement></appmsg></msg>"
        )
        msg = norm(49, 87, xml)
        self.assertEqual(msg.type, "system")
        self.assertEqual(msg.text, "明天停电")
        self.assertEqual(msg.raw["system"], "announcement")

    def test_revoke_system_kind(self):
        msg = norm(10000, 57, '<revokemsg>"A" 撤回了一条消息</revokemsg>')
        self.assertEqual(msg.type, "system")
        self.assertEqual(msg.raw["system"], "revoke")
        self.assertIn("撤回", msg.text)

    def test_call_uses_msg_text(self):
        xml = (
            '<voipmsg type="VoIPBubbleMsg"><VoIPBubbleMsg>'
            "<msg><![CDATA[已在其它设备接听]]></msg>"
            "<roomid>1</roomid></VoIPBubbleMsg></voipmsg>"
        )
        msg = norm(50, 0, xml)
        self.assertEqual(msg.type, "call")
        self.assertEqual(msg.text, "已在其它设备接听")

    def test_card_openim(self):
        xml = (
            '<msg fromusername="123@openim" fromnickname="客服" '
            'content="欢迎咨询" openimdesc="掌上生活App" />'
        )
        msg = norm(65, 0, xml)
        self.assertEqual(msg.type, "card")
        self.assertEqual(msg.title, "客服")
        self.assertEqual(msg.raw["username"], "123@openim")

    def test_reaction_in_system_xml(self):
        xml = (
            '<sysmsg type="reaction"><reaction>'
            '<emoji md5="deadbeef" count="2" /></reaction></sysmsg>'
        )
        msg = norm(10000, 0, xml)
        self.assertEqual(msg.reactions, [
            {"md5": "deadbeef", "name": "", "count": 2}
        ])


if __name__ == "__main__":
    unittest.main()
