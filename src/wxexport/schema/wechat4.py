"""微信 4.x 明文库读取。

4.x 的消息按会话分表：``Msg_<md5(username)>``，会话/联系人分别在
session.db、contact.db。message_content/source 可能是 zstd 压缩的 BLOB。
"""

from __future__ import annotations

import hashlib
import heapq
import re
import sqlite3
from pathlib import Path
from typing import Iterator

import zstandard as zstd

from ..model.entities import Contact, Conversation, conversation_id
from .wechat3 import RawMessage, _connect, _table_exists

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
ZSTD_LIMIT = 64 * 1024 * 1024
RESOURCE_HASH_RE = re.compile(rb"[0-9a-fA-F]{32}")


def _decode_blob(value) -> str:
    """把 TEXT/BLOB 列统一解码为字符串；zstd 压缩内容先解压。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    data = bytes(value)
    if data[:4] == ZSTD_MAGIC:
        try:
            data = zstd.ZstdDecompressor().decompress(data)
        except zstd.ZstdError:
            try:
                data = zstd.ZstdDecompressor().decompress(
                    data, max_output_size=ZSTD_LIMIT
                )
            except zstd.ZstdError:
                return ""
    return data.replace(b"\x00", b"").decode("utf-8", errors="ignore")


def _msg_table(username: str) -> str:
    return "Msg_" + hashlib.md5(username.encode("utf-8")).hexdigest()


# 4.x 部分消息的 local_type 固定为 1，实际类型由 XML 内容决定
TYPE_HINTS = (
    ("<appmsg", 49),
    ("<mmreader", 49),
    ("<voicemsg", 34),
    ("<videomsg", 43),
    ("<emoji", 47),
    ("<location", 48),
    ("<sysmsg", 10000),
    ("<revokemsg", 10000),
    ("<pat", 10000),
    ("<reaction", 10000),
    ("<voipmsg", 50),
    ("<img", 3),
)


def _infer_type(local_type: int, text: str) -> int:
    if local_type not in (0, 1) or not text.startswith("<"):
        return local_type
    head = text[:512]
    for marker, value in TYPE_HINTS:
        if marker in head:
            return value
    return local_type


class Wechat4Schema:
    def __init__(self, account, plain_root: Path):
        self.account = account
        self.plain_root = plain_root
        self._conns: dict[str, sqlite3.Connection] = {}
        self._contacts: dict[str, Contact] | None = None
        self._table_map: dict[str, str] | None = None
        self._sessions: dict[str, dict] | None = None
        self._self_username: str | None = None

    # ---------- 连接 ----------
    def _rel(self, src: Path) -> Path:
        return self.plain_root / src.relative_to(self.account.root)

    def _db(self, src: Path | None) -> sqlite3.Connection | None:
        if src is None:
            return None
        key = str(src)
        if key in self._conns:
            return self._conns[key]
        path = self._rel(src)
        if not path.exists():
            return None
        conn = _connect(path)
        self._conns[key] = conn
        return conn

    def _msg_sources(self) -> list[Path]:
        return list(self.account.msg_dbs) + list(self.account.biz_msg_dbs)

    def _msg_pairs(self) -> list[tuple[Path, sqlite3.Connection]]:
        out: list[tuple[Path, sqlite3.Connection]] = []
        for src in self._msg_sources():
            conn = self._db(src)
            if conn is not None:
                out.append((src, conn))
        return out

    def close(self) -> None:
        for conn in self._conns.values():
            conn.close()
        self._conns.clear()

    def _name2id(self, conn: sqlite3.Connection) -> dict[int, str]:
        if not _table_exists(conn, "Name2Id"):
            return {}
        try:
            return {
                row[0]: row[1]
                for row in conn.execute("SELECT rowid, user_name FROM Name2Id")
            }
        except sqlite3.Error:
            return {}

    # ---------- 联系人 ----------
    def contacts(self) -> dict[str, Contact]:
        if self._contacts is not None:
            return self._contacts
        result: dict[str, Contact] = {}
        id2name: dict[int, str] = {}
        conn = self._db(self.account.contact_db)
        if conn is not None and _table_exists(conn, "contact"):
            cols = {r[1] for r in conn.execute("PRAGMA table_info(contact)")}
            select = ["id", "username"]
            for name in ("nick_name", "remark", "alias"):
                select.append(name if name in cols else f"'' AS {name}")
            for row in conn.execute(f"SELECT {', '.join(select)} FROM contact"):
                username = row[1] or ""
                if not username:
                    continue
                id2name[row[0]] = username
                result[username] = Contact(
                    username=username,
                    nickname=row[2] or "",
                    remark=row[3] or "",
                    alias=row[4] or "",
                )

        if conn is not None and _table_exists(conn, "chat_room"):
            rooms = list(conn.execute("SELECT id, username FROM chat_room"))
            members: dict[int, list[int]] = {}
            if _table_exists(conn, "chatroom_member"):
                for room_id, member_id in conn.execute(
                    "SELECT room_id, member_id FROM chatroom_member"
                ):
                    members.setdefault(room_id, []).append(member_id)
            for room_id, username in rooms:
                if not username:
                    continue
                contact = result.setdefault(username, Contact(username=username))
                contact.is_group = True
                contact.members = [
                    id2name.get(member_id, str(member_id))
                    for member_id in members.get(room_id, [])
                ]
        self._contacts = result
        return result

    def contact_name(self, username: str) -> str:
        contact = self.contacts().get(username)
        return contact.display_name if contact else username

    # ---------- 账号名 ----------
    def resolve_self_username(self) -> str:
        if self._self_username:
            return self._self_username
        candidates: set[str] = set(self.contacts())
        for _, conn in self._msg_pairs():
            candidates.update(self._name2id(conn).values())
        candidates.update(self._session_usernames())

        name = self.account.wxid
        stripped = re.sub(r"_[0-9a-fA-F]{4}$", "", name)
        for candidate in (name, stripped):
            if candidate in candidates:
                self._self_username = candidate
                return candidate
        for candidate in candidates:
            if name.startswith(candidate):
                self._self_username = candidate
                return candidate
        self._self_username = name
        return name

    # ---------- 会话 ----------
    def _session_usernames(self) -> set[str]:
        names: set[str] = set()
        conn = self._db(self.account.session_db)
        if conn is None:
            return names
        for table, column in (
            ("Name2Id", "user_name"),
            ("SessionTable", "username"),
            ("SessionNoContactInfoTable", "username"),
        ):
            if not _table_exists(conn, table):
                continue
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                continue
            names.update(
                row[0] for row in conn.execute(f"SELECT {column} FROM {table}")
                if row[0]
            )
        return names

    def _session_info(self) -> dict[str, dict]:
        if self._sessions is not None:
            return self._sessions
        info: dict[str, dict] = {}
        conn = self._db(self.account.session_db)
        if conn is not None and _table_exists(conn, "SessionTable"):
            cols = {r[1] for r in conn.execute("PRAGMA table_info(SessionTable)")}
            select = ["username"]
            for name in ("summary", "last_timestamp"):
                select.append(name if name in cols else f"'' AS {name}")
            for username, summary, last_ts in conn.execute(
                f"SELECT {', '.join(select)} FROM SessionTable"
            ):
                if username:
                    info[username] = {"summary": summary or "", "last": last_ts or 0}
        if conn is not None and _table_exists(conn, "SessionNoContactInfoTable"):
            cols = {r[1] for r in conn.execute(
                "PRAGMA table_info(SessionNoContactInfoTable)"
            )}
            if "session_title" in cols:
                for username, title in conn.execute(
                    "SELECT username, session_title FROM SessionNoContactInfoTable"
                ):
                    if username and title:
                        info.setdefault(username, {})["title"] = title
        self._sessions = info
        return info

    def _username_table_map(self) -> dict[str, str]:
        if self._table_map is not None:
            return self._table_map
        candidates: set[str] = set(self.contacts())
        candidates.update(self._session_usernames())
        for _, conn in self._msg_pairs():
            candidates.update(self._name2id(conn).values())
        self._table_map = {_msg_table(name): name for name in candidates if name}
        return self._table_map

    def conversations(self, since: int | None = None) -> list[Conversation]:
        table_map = self._username_table_map()
        stats: dict[str, dict] = {}
        for _, conn in self._msg_pairs():
            tables = [
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ) if row[0].startswith("Msg_")
            ]
            for table in tables:
                username = table_map.get(table)
                if not username:
                    continue
                row = conn.execute(
                    f'SELECT COUNT(*), MIN(create_time), MAX(create_time) '
                    f'FROM "{table}"'
                ).fetchone()
                item = stats.setdefault(
                    username, {"count": 0, "first": None, "last": None}
                )
                item["count"] += row[0] or 0
                if row[1] is not None:
                    item["first"] = (
                        row[1] if item["first"] is None else min(item["first"], row[1])
                    )
                if row[2] is not None:
                    item["last"] = (
                        row[2] if item["last"] is None else max(item["last"], row[2])
                    )

        contacts = self.contacts()
        sessions = self._session_info()
        result: list[Conversation] = []
        for username, item in stats.items():
            if since and (item["last"] or 0) < since:
                continue
            contact = contacts.get(username)
            is_group = bool(contact and contact.is_group) or \
                username.endswith("@chatroom")
            if is_group:
                kind = "group"
            elif username.startswith("gh_") or username in {
                "newsapp", "notifymessage", "weixin"
            }:
                kind = "official"
            else:
                kind = "private"
            session = sessions.get(username, {})
            name = contact.display_name if contact else (
                session.get("title") or username
            )
            result.append(
                Conversation(
                    id=conversation_id(username),
                    username=username,
                    name=name,
                    kind=kind,
                    message_count=item["count"],
                    first_time=item["first"],
                    last_time=item["last"],
                    preview=session.get("summary") or "",
                    member_count=len(contact.members) if contact and is_group else 0,
                )
            )
        result.sort(key=lambda c: c.last_time or 0, reverse=True)
        return result

    def find_usernames(self, needle: str) -> list[str]:
        """按名称 / wxid / 会话 ID 匹配会话，用于 --chat 的按需解密。"""
        needle = (needle or "").strip().lower()
        if not needle:
            return []
        contacts = self.contacts()
        sessions = self._session_info()
        names = set(contacts) | self._session_usernames()
        matched: list[str] = []
        for username in names:
            if not username:
                continue
            contact = contacts.get(username)
            name = contact.display_name if contact else (
                sessions.get(username, {}).get("title") or username
            )
            if needle in {
                name.lower(),
                username.lower(),
                conversation_id(username).lower(),
            }:
                matched.append(username)
        return matched

    # ---------- 消息 ----------
    def _iter_table(self, conn: sqlite3.Connection, table: str,
                    since: int | None, shard: str) -> Iterator[RawMessage]:
        columns = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}
        if not {"local_id", "local_type", "create_time", "message_content"} <= columns:
            return
        sender_ids = self._name2id(conn)
        self_username = self.resolve_self_username()
        select = [
            "local_id",
            "server_id" if "server_id" in columns else "0",
            "local_type",
            "real_sender_id" if "real_sender_id" in columns else "0",
            "create_time",
            "message_content",
            "compress_content" if "compress_content" in columns else "NULL",
        ]
        sql = (
            f'SELECT {", ".join(select)} FROM "{table}" ORDER BY create_time, local_id'
        )
        for local_id, server_id, local_type, sender_id, create_time, content, \
                compressed in conn.execute(sql):
            if since and (create_time or 0) < since:
                continue
            text = _decode_blob(content)
            if not text and compressed:
                text = _decode_blob(compressed)
            sender = sender_ids.get(sender_id, "")
            yield RawMessage(
                local_id=local_id or 0,
                server_id=server_id or 0,
                type=_infer_type(local_type or 0, text),
                sub_type=0,
                is_sender=1 if sender == self_username else 0,
                create_time=create_time or 0,
                content=text,
                compress=None,
                extra=None,
                shard=shard,
            )

    def iter_messages(self, username: str, since: int | None = None) -> Iterator[RawMessage]:
        table = _msg_table(username)
        sources = []
        for src, conn in self._msg_pairs():
            if _table_exists(conn, table):
                sources.append(self._iter_table(conn, table, since, src.name))
        return heapq.merge(*sources, key=lambda m: (m.create_time, m.local_id))

    # ---------- 附件 ----------
    def media_hash(self, server_id: int | None = None,
                   local_id: int | None = None,
                   create_time: int | None = None) -> str | None:
        """从 message_resource.db 取附件在磁盘上的 hash。

        4.x 的图片文件名不是 XML 里的 md5，而是资源库 packed_info 中记录的
        hash；导出的图片解密后 md5 才与 XML md5 一致。
        """
        src = self.account.root / "db_storage" / "message" / "message_resource.db"
        conn = self._db(src)
        if conn is None:
            return None
        packed = None
        if server_id:
            try:
                row = conn.execute(
                    "SELECT packed_info FROM MessageResourceInfo "
                    "WHERE message_svr_id=? AND packed_info IS NOT NULL "
                    "ORDER BY message_id DESC LIMIT 1",
                    (int(server_id),),
                ).fetchone()
                packed = row[0] if row else None
            except sqlite3.Error:
                packed = None
        if not packed and local_id and create_time:
            try:
                row = conn.execute(
                    "SELECT packed_info FROM MessageResourceInfo "
                    "WHERE message_local_id=? AND message_create_time=? "
                    "AND packed_info IS NOT NULL "
                    "ORDER BY message_id DESC LIMIT 1",
                    (int(local_id), int(create_time)),
                ).fetchone()
                packed = row[0] if row else None
            except sqlite3.Error:
                packed = None
        if not packed:
            return None
        match = RESOURCE_HASH_RE.search(bytes(packed))
        return match.group(0).decode("ascii").lower() if match else None

    def voice_blob(self, raw: RawMessage) -> bytes | None:
        """4.x 语音数据在 db_storage/message/media_*.db 的 VoiceInfo 表。"""
        media_dir = self.account.root / "db_storage" / "message"
        for src in sorted(media_dir.glob("media_*.db")):
            conn = self._db(src)
            if conn is None or not _table_exists(conn, "VoiceInfo"):
                continue
            queries = [
                ("SELECT voice_data FROM VoiceInfo "
                 "WHERE local_id=? AND create_time=?",
                 (raw.local_id, raw.create_time)),
                ("SELECT voice_data FROM VoiceInfo WHERE svr_id=?",
                 (raw.server_id,)),
                ("SELECT voice_data FROM VoiceInfo WHERE local_id=?",
                 (raw.local_id,)),
            ]
            for sql, args in queries:
                try:
                    row = conn.execute(sql, args).fetchone()
                except sqlite3.Error:
                    break
                if row and row[0]:
                    return bytes(row[0])
        return None
