from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any


def conversation_id(username: str) -> str:
    return "c_" + hashlib.sha1(username.encode("utf-8")).hexdigest()[:10]


@dataclass
class Contact:
    username: str
    nickname: str = ""
    remark: str = ""
    alias: str = ""
    is_group: bool = False
    members: list[str] = field(default_factory=list)

    @property
    def display_name(self) -> str:
        return self.remark or self.nickname or self.alias or self.username

    def to_json(self) -> dict:
        return {
            "username": self.username,
            "nickname": self.nickname,
            "remark": self.remark,
            "alias": self.alias,
        }


@dataclass
class Attachment:
    kind: str                      # image / voice / video / file / sticker
    path: str | None = None        # 相对导出根目录
    mime: str | None = None
    size: int | None = None
    sha256: str | None = None
    duration_ms: int | None = None
    width: int | None = None
    height: int | None = None
    status: str = "ok"             # ok / partial / unresolved / skipped
    status_reason: str | None = None  # 机器可读原因：encrypted_cache / thumb_only / not_downloaded / download_failed / error
    original: str | None = None    # 库内原始引用，便于溯源
    detail: str | None = None

    def to_json(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v is not None}


@dataclass
class Message:
    id: str
    conversation_id: str
    seq: int
    server_id: int | None
    sender: dict
    type: str
    raw_type: int
    created_at: str
    text: str = ""
    title: str = ""
    desc: str = ""
    quoted: dict | None = None
    attachments: list[Attachment] = field(default_factory=list)
    reactions: list[dict] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> dict:
        from .. import SCHEMA_VERSION

        return {
            "schema": SCHEMA_VERSION,
            "id": self.id,
            "conversation_id": self.conversation_id,
            "seq": self.seq,
            "server_id": str(self.server_id) if self.server_id else None,
            "sender": self.sender,
            "type": self.type,
            "raw_type": self.raw_type,
            "created_at": self.created_at,
            "text": self.text,
            "title": self.title,
            "desc": self.desc,
            "quoted": self.quoted,
            "attachments": [a.to_json() for a in self.attachments],
            "reactions": self.reactions,
            "raw": self.raw,
        }


@dataclass
class Conversation:
    id: str
    username: str
    name: str
    kind: str
    message_count: int = 0
    first_time: int | None = None
    last_time: int | None = None
    preview: str = ""
    member_count: int = 0

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "username": self.username,
            "name": self.name,
            "kind": self.kind,
            "message_count": self.message_count,
            "first_time": self.first_time,
            "last_time": self.last_time,
            "preview": self.preview,
            "member_count": self.member_count,
            "path": f"conversations/{self.id}/messages.jsonl",
        }
