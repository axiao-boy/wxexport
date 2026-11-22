"""把 3.x 原始记录转换为统一模型。"""

from __future__ import annotations

import re
from datetime import datetime

import lz4.block

from ..schema.codec import (
    iter_fields,
    parse_xml,
    strip_group_sender,
    xml_attrs,
    xml_text,
)
from ..schema.wechat3 import RawMessage
from .entities import Attachment, Contact, Conversation, Message

TYPE_MAP = {
    1: "text",
    3: "image",
    34: "voice",
    37: "system",
    42: "card",
    43: "video",
    47: "sticker",
    48: "location",
    49: "app",
    50: "call",
    62: "video",
    65: "card",
    66: "card",
    67: "card",
    10000: "system",
    10002: "system",
}

APP_SUBTYPE = {
    3: "music",
    4: "link",
    5: "link",
    6: "file",
    7: "game",
    8: "sticker",
    17: "location_share",
    19: "forward",
    24: "note",
    33: "miniprogram",
    36: "miniprogram",
    40: "link",
    47: "redpacket",
    51: "channel",
    53: "solitaire",
    57: "quote",
    63: "channel",
    68: "link",
    74: "file",
    87: "announcement",
    111: "shop",
    124: "gift",
    2000: "transfer",
    2001: "redpacket",
    2002: "redpacket",
    2003: "redpacket",
}

SYSTEM_SUBTYPE = {
    1: "revoke",
    4: "pat",
    5: "invite",
    57: "revoke",
}

TAG_RE = re.compile(r"<[^>]+>")

GROUP_NAME_RE = re.compile(
    r'^["“]?(?P<actor>.+?)["”]?\s*修改群名为\s*["“]?(?P<new>.+?)["”]?\s*$'
)
NICKNAME_RE = re.compile(
    r'^["“]?(?P<actor>.+?)["”]?\s*(?:修改群昵称为|将群昵称修改为)\s*'
    r'["“]?(?P<new>.+?)["”]?\s*$'
)


def _iso(ts: int) -> str:
    if not ts:
        return ""
    return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def _clean_xml_text(text: str) -> str:
    return TAG_RE.sub("", text or "").strip()


def decode_compress(blob: bytes | None) -> str:
    """解压 CompressContent 中的 LZ4 block XML；未压缩内容原样解码。"""
    if not blob:
        return ""
    try:
        data = lz4.block.decompress(blob, uncompressed_size=len(blob) << 8)
    except lz4.block.LZ4BlockError:
        data = blob
    return data.replace(b"\x00", b"").decode("utf-8", errors="ignore")


def _sender_from_extra(blob: bytes | None) -> str | None:
    """3.9.x 群消息把真实发送者放在 BytesExtra 的嵌套 protobuf 里。"""
    if not blob:
        return None
    for field, wire, value in iter_fields(blob):
        if field != 3 or wire != 2 or not isinstance(value, bytes):
            continue
        for sub_field, sub_wire, sub_value in iter_fields(value):
            if sub_field != 2 or sub_wire != 2:
                continue
            text = sub_value.decode("utf-8", "ignore")
            if text.startswith("wxid_") and "\\" not in text and "/" not in text:
                return text
    return None


def _sender_of(raw: RawMessage, username: str, conv: Conversation,
               contacts: dict[str, Contact], self_wxid: str) -> tuple[dict, str]:
    """返回 (sender 字段, 去掉前缀后的正文)。"""
    content = raw.content or ""
    if raw.is_sender:
        return {
            "id": self_wxid,
            "name": contacts[self_wxid].display_name if self_wxid in contacts else "我",
            "is_self": True,
        }, content

    sender_id = username
    if conv.kind == "group":
        found, stripped = strip_group_sender(content)
        if found:
            sender_id, content = found, stripped
        else:
            sender_id = _sender_from_extra(raw.extra) or sender_id
    contact = contacts.get(sender_id)
    return {
        "id": sender_id,
        "name": contact.display_name if contact else sender_id,
        "is_self": False,
    }, content


def _quote_from_xml(root, raw_content: str) -> dict | None:
    appmsg = root.find("appmsg")
    if appmsg is None:
        return None
    refer = appmsg.find("refermsg")
    if refer is None:
        return None
    content = xml_text(refer, "content")
    if content.startswith("<"):
        nested = parse_xml(content)
        if nested is not None:
            app = nested.find("appmsg")
            content = xml_text(app, "title") if app is not None else ""
            if not content:
                content = xml_text(nested, "title")
            if not content:
                content = _clean_xml_text(nested.findtext(".//*") or "")
    return {
        "id": xml_text(refer, "svrid"),
        "sender_name": xml_text(refer, "displayname") or xml_text(refer, "chatusr"),
        "text": _clean_xml_text(content)[:200],
    }


def normalize(raw: RawMessage, conv: Conversation, contacts: dict[str, Contact],
              self_wxid: str, seq: int) -> Message:
    sender, content = _sender_of(raw, conv.username, conv, contacts, self_wxid)
    msg = Message(
        id=f"{conv.id}:{seq}",
        conversation_id=conv.id,
        seq=seq,
        server_id=raw.server_id,
        sender=sender,
        type="other",
        raw_type=raw.type,
        created_at=_iso(raw.create_time),
        raw={
            "local_id": raw.local_id,
            "sub_type": raw.sub_type,
            "shard": raw.shard,
            "server_id": raw.server_id,
            "create_time": raw.create_time,
        },
    )

    base_type = TYPE_MAP.get(raw.type, "other")
    xml_text_content = content if content.strip().startswith("<") else ""
    if not xml_text_content and raw.compress:
        xml_text_content = decode_compress(raw.compress)
    root = parse_xml(xml_text_content) if xml_text_content else None

    if base_type == "text":
        msg.type = "text"
        msg.text = content
        return msg

    if base_type == "image":
        msg.type = "image"
        attrs = xml_attrs(root, ".//img") if root is not None else {}
        msg.raw.update(
            {
                "md5": attrs.get("md5"),
                "aeskey": attrs.get("aeskey"),
                "cdnthumbaeskey": attrs.get("cdnthumbaeskey"),
                "width": attrs.get("cdnthumbwidth"),
                "height": attrs.get("cdnthumbheight"),
            }
        )
        from .entities import Attachment

        msg.attachments.append(
            Attachment(
                kind="image",
                width=_int(attrs.get("cdnthumbwidth")),
                height=_int(attrs.get("cdnthumbheight")),
            )
        )
        return msg

    if base_type == "voice":
        msg.type = "voice"
        attrs = xml_attrs(root, ".//voicemsg") if root is not None else {}
        from .entities import Attachment

        msg.attachments.append(
            Attachment(kind="voice", duration_ms=_int(attrs.get("voicelength")))
        )
        return msg

    if base_type == "video":
        msg.type = "video"
        attrs = xml_attrs(root, ".//videomsg") if root is not None else {}
        msg.raw["md5"] = attrs.get("md5")
        from .entities import Attachment

        seconds = _int(attrs.get("playlength"))
        msg.attachments.append(
            Attachment(kind="video", duration_ms=seconds * 1000 if seconds else None)
        )
        return msg

    if base_type == "sticker":
        msg.type = "sticker"
        attrs = xml_attrs(root, ".//emoji") if root is not None else {}
        msg.raw.update({
            "md5": attrs.get("md5"),
            "cdn_url": attrs.get("cdnurl") or attrs.get("encrypturl"),
            "size": _int(attrs.get("len")),
        })
        from .entities import Attachment

        msg.attachments.append(Attachment(kind="sticker", detail=attrs.get("md5") or ""))
        return msg

    if base_type == "location":
        attrs = xml_attrs(root, ".//location") if root is not None else {}
        msg.type = "location"
        msg.title = attrs.get("poiname") or attrs.get("label") or "位置"
        msg.text = attrs.get("label") or ""
        msg.raw.update({"x": attrs.get("x"), "y": attrs.get("y")})
        return msg

    if base_type == "card":
        attrs = dict(root.attrib) if root is not None else {}
        msg.type = "card"
        msg.title = (attrs.get("nickname") or attrs.get("fromnickname")
                     or "名片")
        msg.desc = (attrs.get("openimdesc") or attrs.get("content")
                    or attrs.get("alias") or attrs.get("username") or "")
        msg.raw["username"] = attrs.get("username") or attrs.get("fromusername")
        return msg

    if base_type == "system":
        msg.type = "system"
        msg.text = _system_text(xml_text_content, content)
        kind = _system_kind(root, raw.sub_type, msg.text)
        if kind:
            msg.raw["system"] = kind
            event = _system_event(kind, root, msg.text)
            if event:
                msg.raw["system_event"] = event
        msg.reactions = _reactions_from_xml(root)
        return msg

    if base_type == "call":
        msg.type = "call"
        text = xml_text(root, ".//msg") if root is not None else ""
        msg.text = _clean_xml_text(text) or _clean_xml_text(content) or "通话"
        return msg

    if base_type == "app":
        return _normalize_app(msg, raw, root, content)

    msg.type = "other"
    msg.text = content
    return msg


def _normalize_app(msg: Message, raw: RawMessage, root, content: str) -> Message:
    if root is None:
        msg.type = "link"
        msg.text = content
        return msg

    appmsg = root.find("appmsg")
    sub_type = raw.sub_type
    if appmsg is not None:
        sub_type = _int(xml_text(appmsg, "type")) or sub_type
    kind = APP_SUBTYPE.get(sub_type, "link")

    title = xml_text(appmsg, "title") if appmsg is not None else ""
    des = xml_text(appmsg, "des") if appmsg is not None else ""
    url = xml_text(appmsg, "url") if appmsg is not None else ""

    if kind == "quote":
        msg.type = "text"
        quote = _quote_from_xml(root, content)
        if quote:
            msg.quoted = quote
        msg.text = title or des or "[引用消息]"
        return msg

    if kind == "sticker":
        md5 = ""
        if appmsg is not None:
            info = appmsg.find(".//emojiinfo")
            md5 = (xml_text(appmsg, ".//emoticonmd5")
                   or (info.get("md5", "") if info is not None else ""))
        msg.type = "sticker"
        msg.raw["md5"] = md5
        msg.attachments.append(Attachment(kind="sticker", detail=md5))
        return msg

    if kind == "location_share":
        msg.type = "location"
        msg.title = title or "位置共享"
        msg.text = des or title
        return msg

    if kind == "note":
        msg.type = "note"
        msg.title = title or "收藏笔记"
        msg.text = _clean_xml_text(des)
        return msg

    if kind == "solitaire":
        msg.type = "solitaire"
        msg.title = title
        msg.text = des or title
        return msg

    if kind == "announcement":
        text = ""
        if appmsg is not None:
            text = (xml_text(appmsg, "textannouncement")
                    or xml_text(appmsg, "xmlpuretext"))
        msg.type = "system"
        msg.text = _clean_xml_text(text) or _clean_xml_text(des) or title
        msg.raw["system"] = "announcement"
        return msg

    if kind == "forward":
        count = re.search(r'<datalist count="(\d+)"', content or "")
        if count:
            msg.raw["record_count"] = int(count.group(1))

    fee = ""
    if kind in ("transfer", "redpacket") and appmsg is not None:
        pay = appmsg.find("wcpayinfo")
        if pay is not None:
            fee = xml_text(pay, "feedesc")
            msg.raw.update({
                "feedesc": fee,
                "transfer_id": xml_text(pay, "transferid"),
                "transaction_id": xml_text(pay, "transcationid"),
                "pay_subtype": _int(xml_text(pay, "paysubtype")),
                "sendertitle": xml_text(pay, "sendertitle"),
                "receivertitle": xml_text(pay, "receivertitle"),
            })
        if not title:
            title = "微信转账" if kind == "transfer" else "微信红包"

    msg.type = kind
    msg.title = title
    msg.desc = _clean_xml_text(des) or fee
    if kind in ("transfer", "redpacket") and not msg.desc and appmsg is not None:
        msg.desc = _clean_xml_text(xml_text(appmsg, "content"))
    if url:
        msg.raw["url"] = url

    if kind == "file" and appmsg is not None:
        attach = appmsg.find("appattach")
        if attach is not None:
            msg.raw["size"] = _int(xml_text(attach, "totallen"))
            msg.raw["ext"] = xml_text(attach, "fileext")
            msg.raw["attach_id"] = xml_text(attach, "attachid")
            title = title or xml_text(attach, "filename")
            msg.title = title
        msg.attachments.append(
            Attachment(kind="file", size=_int(msg.raw.get("size")), detail=title)
        )
    return msg


def _system_kind(root, sub_type: int, text: str = "") -> str | None:
    if root is not None:
        tag = root.tag if isinstance(root.tag, str) else ""
        if tag == "revokemsg":
            return "revoke"
        if tag in ("pat", "reaction"):
            return tag
        if root.find(".//revokemsg") is not None:
            return "revoke"
        if root.find(".//pat") is not None:
            return "pat"
        if tag == "sysmsg":
            kind = root.get("type")
            if kind in ("revoke", "pat", "invite", "reaction", "edit"):
                return kind
    if text:
        if "修改群名为" in text:
            return "group_name_change"
        if "修改群昵称" in text or "群昵称修改为" in text:
            return "member_nickname_change"
        if "撤回了一条消息" in text:
            return "revoke"
    return SYSTEM_SUBTYPE.get(sub_type)


def _system_event(kind: str, root, text: str) -> dict | None:
    """把系统消息还原为结构化事件；本地无留存的内容明确标注不可得。"""
    if kind == "group_name_change":
        match = GROUP_NAME_RE.match(text)
        if not match:
            return {"kind": kind}
        return {
            "kind": kind,
            "actor": match.group("actor").strip(),
            "new_name": match.group("new").strip(),
        }
    if kind == "member_nickname_change":
        match = NICKNAME_RE.match(text)
        if not match:
            return {"kind": kind}
        return {
            "kind": kind,
            "actor": match.group("actor").strip(),
            "new_name": match.group("new").strip(),
        }
    if kind == "revoke":
        event: dict = {
            "kind": "revoke",
            "original_available": False,
            "note": "微信本地不保留撤回前内容",
        }
        if root is not None:
            revoked_id = root.findtext(".//revokemsg/newmsgid") or ""
            session = root.findtext(".//revokemsg/session") or ""
            if revoked_id:
                event["revoked_message_id"] = revoked_id
            if session:
                event["session"] = session
        return event
    if kind == "edit":
        return {
            "kind": "edit",
            "original_available": False,
            "note": "微信本地不保留编辑前内容",
        }
    return None


def _reactions_from_xml(root) -> list[dict]:
    """从系统消息 XML 中提取表情回复（Reaction）。"""
    if root is None:
        return []
    out: list[dict] = []
    seen: set[int] = set()
    for node in root.iter():
        if not isinstance(node.tag, str) or node.tag != "reaction":
            continue
        for emoji in node.iter("emoji"):
            seen.add(id(emoji))
            item = _reaction_item(emoji)
            if item:
                out.append(item)
    for node in root.iter():
        if (isinstance(node.tag, str) and node.tag == "emoji"
                and node.get("count") and id(node) not in seen):
            item = _reaction_item(node)
            if item:
                out.append(item)
    return out


def _reaction_item(node) -> dict | None:
    md5 = node.get("md5") or node.get("emoticonmd5") or ""
    name = node.get("name") or node.get("text") or ""
    if not (md5 or name):
        return None
    return {"md5": md5, "name": name, "count": _int(node.get("count")) or 1}


def _system_text(xml_content: str, raw_content: str) -> str:
    root = parse_xml(xml_content)
    if root is not None:
        replace = root.findtext(".//replacemsg") or ""
        if replace:
            return _clean_xml_text(replace)
        content = root.findtext(".//content") or ""
        if content:
            return _clean_xml_text(content)
        if root.tag == "sysmsg" and root.text:
            return root.text.strip()
    return _clean_xml_text(raw_content) or "[系统消息]"


def _int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
