"""微信 3.x 数据库读取。

注意：所有连接都指向解密后的明文库（只读）。
"""

from __future__ import annotations

import heapq
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from ..model.entities import Contact, Conversation, conversation_id


@dataclass
class RawMessage:
    local_id: int
    server_id: int
    type: int
    sub_type: int
    is_sender: int
    create_time: int
    content: str
    compress: bytes | None
    extra: bytes | None
    shard: str


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    conn.text_factory = lambda b: b.decode("utf-8", "replace")
    return conn


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "select 1 from sqlite_master where type='table' and name=?", (name,)
    ).fetchone()
    return bool(row)


class Wechat3Schema:
    def __init__(self, account, plain_root: Path):
        self.account = account
        self.plain_root = plain_root
        self._conns: dict[str, sqlite3.Connection] = {}
        self._media_conns: list[sqlite3.Connection] = []
        self._media_cache: list[tuple[int, sqlite3.Connection]] | None = None
        self._contacts: dict[str, Contact] | None = None

    # ---------- 连接 ----------
    def _rel(self, src: Path) -> Path:
        return self.plain_root / src.relative_to(self.account.root)

    def _db(self, src: Path) -> sqlite3.Connection | None:
        key = str(src)
        if key in self._conns:
            return self._conns[key]
        path = self._rel(src)
        if not path.exists():
            return None
        conn = _connect(path)
        self._conns[key] = conn
        return conn

    def _msg_pairs(self) -> list[tuple[Path, sqlite3.Connection]]:
        out = []
        for src in self.account.msg_dbs:
            conn = self._db(src)
            if conn is not None:
                out.append((src, conn))
        return out

    def _msg_conns(self) -> list[sqlite3.Connection]:
        return [conn for _, conn in self._msg_pairs()]

    def _media_conns_list(self) -> list[sqlite3.Connection]:
        if not self._media_conns:
            for src in self.account.media_dbs:
                conn = self._db(src)
                if conn is not None:
                    self._media_conns.append(conn)
        return self._media_conns

    def _media_ready(self) -> list[tuple[int, sqlite3.Connection]]:
        if self._media_cache is None:
            cache: list[tuple[int, sqlite3.Connection]] = []
            for src in self.account.media_dbs:
                conn = self._db(src)
                if conn is None or not _table_exists(conn, "Media"):
                    continue
                cols = {r[1] for r in conn.execute("PRAGMA table_info(Media)")}
                if "Buf" not in cols:
                    continue
                match = re.search(r"MediaMSG(\d+)", src.name, re.IGNORECASE)
                cache.append((int(match.group(1)) if match else len(cache), conn))
            self._media_cache = cache
        return self._media_cache

    def close(self) -> None:
        for conn in list(self._conns.values()):
            conn.close()
        self._conns.clear()
        self._media_conns.clear()
        self._media_cache = None

    # ---------- 联系人 ----------
    def contacts(self) -> dict[str, Contact]:
        if self._contacts is not None:
            return self._contacts
        result: dict[str, Contact] = {}
        src = self.account.contact_db
        conn = self._db(src) if src else None
        if conn is not None and _table_exists(conn, "Contact"):
            cols = {r[1] for r in conn.execute("PRAGMA table_info(Contact)")}
            select = ["UserName"]
            for name in ("NickName", "Remark", "Alias"):
                select.append(name if name in cols else f"'' as {name}")
            for row in conn.execute(f"SELECT {', '.join(select)} FROM Contact"):
                username = row[0] or ""
                if not username:
                    continue
                result[username] = Contact(
                    username=username,
                    nickname=row[1] or "",
                    remark=row[2] or "",
                    alias=row[3] or "",
                )
        if conn is not None and _table_exists(conn, "ChatRoom"):
            for name, members in conn.execute(
                "SELECT ChatRoomName, UserNameList FROM ChatRoom"
            ):
                contact = result.setdefault(name, Contact(username=name))
                contact.is_group = True
                contact.members = [m for m in (members or "").split(";") if m]
                if not contact.nickname:
                    contact.nickname = name
        self._contacts = result
        return result

    def contact_name(self, username: str) -> str:
        contact = self.contacts().get(username)
        return contact.display_name if contact else username

    # ---------- 会话 ----------
    def conversations(self, since: int | None = None) -> list[Conversation]:
        stats: dict[str, dict] = {}
        for conn in self._msg_conns():
            if not _table_exists(conn, "MSG") or not _table_exists(conn, "Name2ID"):
                continue
            id2name = {
                row[0]: row[1]
                for row in conn.execute("SELECT rowid, UsrName FROM Name2ID")
            }
            sql = (
                "SELECT TalkerId, COUNT(*), MIN(CreateTime), MAX(CreateTime) "
                "FROM MSG GROUP BY TalkerId"
            )
            for talker_id, count, first, last in conn.execute(sql):
                username = id2name.get(talker_id)
                if not username:
                    continue
                item = stats.setdefault(
                    username, {"count": 0, "first": None, "last": None}
                )
                item["count"] += count
                item["first"] = first if item["first"] is None else min(item["first"], first)
                item["last"] = last if item["last"] is None else max(item["last"], last)

        contacts = self.contacts()
        result: list[Conversation] = []
        for username, item in stats.items():
            if since and (item["last"] or 0) < since:
                continue
            contact = contacts.get(username)
            is_group = bool(contact and contact.is_group) or username.endswith("@chatroom")
            kind = "group" if is_group else (
                "official" if username.startswith("gh_") else "private"
            )
            result.append(
                Conversation(
                    id=conversation_id(username),
                    username=username,
                    name=contact.display_name if contact else username,
                    kind=kind,
                    message_count=item["count"],
                    first_time=item["first"],
                    last_time=item["last"],
                    member_count=len(contact.members) if contact and is_group else 0,
                )
            )
        result.sort(key=lambda c: c.last_time or 0, reverse=True)
        return result

    # ---------- 消息 ----------
    def _shard_iter(self, conn: sqlite3.Connection, username: str,
                    since: int | None, shard: str) -> Iterator[RawMessage]:
        if not _table_exists(conn, "MSG") or not _table_exists(conn, "Name2ID"):
            return
        talker_ids = [
            row[0]
            for row in conn.execute(
                "SELECT rowid FROM Name2ID WHERE UsrName = ?", (username,)
            )
        ]
        if not talker_ids:
            return
        cols = {r[1] for r in conn.execute("PRAGMA table_info(MSG)")}
        content_col = "StrContent" if "StrContent" in cols else "''"
        compress_col = "CompressContent" if "CompressContent" in cols else "NULL"
        extra_col = "BytesExtra" if "BytesExtra" in cols else "NULL"
        sql = (
            "SELECT localId, MsgSvrID, Type, SubType, IsSender, CreateTime, "
            f"{content_col}, {compress_col}, {extra_col} FROM MSG "
            f"WHERE TalkerId IN ({','.join('?' * len(talker_ids))}) "
            "ORDER BY CreateTime, localId"
        )
        for row in conn.execute(sql, talker_ids):
            if since and (row[5] or 0) < since:
                continue
            yield RawMessage(
                local_id=row[0] or 0,
                server_id=row[1] or 0,
                type=row[2] or 0,
                sub_type=row[3] or 0,
                is_sender=row[4] or 0,
                create_time=row[5] or 0,
                content=row[6] or "",
                compress=row[7] if isinstance(row[7], bytes) else None,
                extra=row[8] if isinstance(row[8], bytes) else None,
                shard=shard,
            )

    def iter_messages(self, username: str, since: int | None = None) -> Iterator[RawMessage]:
        sources = [
            self._shard_iter(conn, username, since, src.name)
            for src, conn in self._msg_pairs()
        ]
        return heapq.merge(*sources, key=lambda m: (m.create_time, m.local_id))

    # ---------- 语音 ----------
    def voice_blob(self, raw: RawMessage) -> bytes | None:
        for shard, conn in self._media_ready():
            # 3.x 的语音 Key = (分片序号 + 1) << 40 | localId，音频在 Buf 列
            key = ((shard + 1) << 40) + raw.local_id
            row = conn.execute("SELECT Buf FROM Media WHERE Key = ?", (key,)).fetchone()
            if row and isinstance(row[0], bytes) and len(row[0]) > 100:
                return row[0]
        return None
