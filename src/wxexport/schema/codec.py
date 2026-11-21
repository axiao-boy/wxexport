from __future__ import annotations

import re
import xml.etree.ElementTree as ET

# 微信偶尔写入 XML 1.0 禁止的控制字符引用（如 &#x01;）。
INVALID_XML_CHAR_REF_RE = re.compile(
    r"&#(?:x0*(?:[0-8BCEF]|1[0-9A-F])|0*(?:[0-8]|1[124-9]|2[0-9]|3[01]));",
    re.IGNORECASE,
)


def iter_fields(buf: bytes):
    """极简 protobuf wire 解析：yield (field_no, wire_type, value)。"""
    i = 0
    n = len(buf)
    while i < n:
        key, i = _varint(buf, i)
        if key is None:
            return
        field_no, wire = key >> 3, key & 7
        if field_no == 0:
            return
        if wire == 0:
            value, i = _varint(buf, i)
            if value is None:
                return
        elif wire == 1:
            value = buf[i:i + 8]
            i += 8
        elif wire == 2:
            length, i = _varint(buf, i)
            if length is None or length > n - i:
                return
            value = buf[i:i + length]
            i += length
        elif wire == 5:
            value = buf[i:i + 4]
            i += 4
        else:
            return
        yield field_no, wire, value


def _varint(buf: bytes, i: int):
    result = 0
    shift = 0
    while i < len(buf) and shift < 64:
        byte = buf[i]
        result |= (byte & 0x7F) << shift
        i += 1
        if not byte & 0x80:
            return result, i
        shift += 7
    return None, i


def pb_strings(blob: bytes | None, depth: int = 0) -> list[str]:
    """从 protobuf blob 中递归提取可读字符串（用于附件路径等）。"""
    if not blob or depth > 4:
        return []
    out: list[str] = []
    for _, wire, value in iter_fields(blob):
        if wire != 2 or not isinstance(value, bytes):
            continue
        text = _try_text(value)
        if text and len(text) >= 2:
            out.append(text)
        out.extend(pb_strings(value, depth + 1))
    return out


def _try_text(data: bytes) -> str | None:
    if len(data) < 2 or len(data) > 4096:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    if printable / len(text) < 0.95:
        return None
    return text


def parse_xml(text: str) -> ET.Element | None:
    if not text:
        return None
    text = text.strip()
    if not text.startswith("<"):
        return None
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        cleaned = INVALID_XML_CHAR_REF_RE.sub("", text)
        if cleaned == text:
            return None
        try:
            return ET.fromstring(cleaned)
        except ET.ParseError:
            return None


def xml_attrs(root: ET.Element, path: str) -> dict[str, str]:
    node = root.find(path)
    if node is None:
        return {}
    return dict(node.attrib)


def xml_text(root: ET.Element, path: str, default: str = "") -> str:
    node = root.find(path)
    if node is None or node.text is None:
        return default
    return node.text.strip()


def strip_group_sender(content: str) -> tuple[str | None, str]:
    """群消息内容前缀 'wxid_xxx:\\n' 拆出真实发送者。"""
    if content.startswith("<"):
        return None, content
    m = re.match(r"^([A-Za-z0-9_\-@.]+):\n", content)
    if m:
        return m.group(1), content[m.end():]
    return None, content


def extract_xml_attr(xml: str, name: str) -> str:
    m = re.search(rf'{name}\s*=\s*"([^"]*)"', xml)
    return m.group(1) if m else ""
