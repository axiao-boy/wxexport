from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

from .. import SCHEMA_VERSION
from ..media.resolver import MediaResolver
from ..model.entities import Conversation
from ..model.normalizer import normalize
from ..schema.wechat3 import Wechat3Schema


class Exporter:
    def __init__(self, account, schema: Wechat3Schema, export_root: Path,
                 resolver: MediaResolver, state_path: Path,
                 incremental: bool = False):
        self.account = account
        self.schema = schema
        self.export_root = export_root
        self.resolver = resolver
        self.state_path = state_path
        self.incremental = incremental
        self.state = self._load_state()
        self.contacts = self.schema.contacts()
        self.stats = {
            "conversations": 0,
            "messages": 0,
            "attachments_ok": 0,
            "attachments_unresolved": 0,
        }

    def _load_state(self) -> dict:
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text("utf-8"))
            except Exception:
                return {}
        return {"conversations": {}}

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(self.state, ensure_ascii=False, indent=2), "utf-8"
        )

    def _resume_point(self, path: Path) -> tuple[int, int | None, int | None]:
        """返回 (已完成行数, 最后消息时间, 最后 local_id)。

        崩溃可能留下不完整的尾行，这里会先截断，再从实际文件恢复进度，
        不依赖可能落后的状态文件。
        """
        if not path.exists() or path.stat().st_size == 0:
            return 0, None, None
        with path.open("rb+") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(size - 1)
            if fh.read(1) != b"\n":
                cut = -1
                pos = size
                while pos > 0 and cut < 0:
                    step = min(1 << 16, pos)
                    fh.seek(pos - step)
                    idx = fh.read(step).rfind(b"\n")
                    if idx >= 0:
                        cut = pos - step + idx + 1
                    pos -= step
                fh.truncate(max(cut, 0))

        count = 0
        last_line = b""
        with path.open("rb") as fh:
            for line in fh:
                if line.strip():
                    count += 1
                    last_line = line
        if not last_line:
            return 0, None, None
        try:
            item = json.loads(last_line)
            created = item.get("created_at")
            timestamp = (
                int(datetime.fromisoformat(created).timestamp()) if created else None
            )
            local_id = int((item.get("raw") or {}).get("local_id") or 0)
        except Exception as exc:
            raise ValueError(
                f"{path} 末尾内容无法解析，请使用 --full 重新导出"
            ) from exc
        return count, timestamp, local_id

    def run(self, conversations: list[Conversation], progress=None,
            message_progress=None) -> dict:
        conv_root = self.export_root / "conversations"
        if not self.incremental:
            if conv_root.exists():
                shutil.rmtree(conv_root)
            self.state = {"conversations": {}}
        conv_root.mkdir(parents=True, exist_ok=True)

        emitted: list[Conversation] = []
        total = len(conversations)
        for index, conv in enumerate(conversations, 1):
            count = self._export_conversation(
                conv, index, total, message_progress
            )
            conv.message_count = count
            emitted.append(conv)
            self.stats["conversations"] += 1
            self._save_state()
            if progress:
                progress(index, total, conv, count)

        self._write_index(emitted)
        self._save_state()
        return self._write_manifest(emitted)

    def _export_conversation(self, conv: Conversation, conv_index: int = 1,
                             conv_total: int = 1, message_progress=None) -> int:
        conv_dir = self.export_root / "conversations" / conv.id
        conv_dir.mkdir(parents=True, exist_ok=True)
        media_dir = conv_dir / "media"
        messages_path = conv_dir / "messages.jsonl"

        meta_path = conv_dir / "conversation.json"
        prev_meta: dict = {}
        resuming = self.incremental and messages_path.exists()
        seq, last_ts, last_local_id = 0, None, None
        if resuming:
            if meta_path.exists():
                try:
                    prev_meta = json.loads(meta_path.read_text("utf-8"))
                except Exception:
                    prev_meta = {}
            seq, last_ts, last_local_id = self._resume_point(messages_path)
            if seq == 0:
                resuming = False
        since = last_ts if resuming else None
        mode = "a" if resuming else "w"

        contacts = self.contacts
        self_wxid = getattr(self.account, "self_username", None) or self.account.wxid
        new_count = 0
        first_time = None
        last_time = None
        expected = conv.message_count or seq
        step = max(1, expected // 100) if expected else 0
        with open(messages_path, mode, encoding="utf-8") as fh:
            for raw in self.schema.iter_messages(conv.username, since):
                # 断点所在秒内可能有多条消息，按 (create_time, local_id) 跳过已导出的
                if resuming and last_ts is not None:
                    if raw.create_time < last_ts:
                        continue
                    if (raw.create_time == last_ts
                            and raw.local_id <= (last_local_id or 0)):
                        continue
                seq += 1
                if first_time is None:
                    first_time = raw.create_time
                last_time = raw.create_time
                message = normalize(raw, conv, contacts, self_wxid, seq)
                self.resolver.resolve(message, raw, media_dir, conv)
                fh.write(json.dumps(message.to_json(), ensure_ascii=False) + "\n")
                new_count += 1
                if (message_progress and step
                        and (seq % step == 0 or seq >= expected)):
                    message_progress(
                        conv_index, conv_total, conv, seq, expected
                    )

        total = seq
        self.stats["messages"] += new_count
        if resuming and prev_meta.get("first_time"):
            first_time = prev_meta["first_time"]
        elif first_time is None:
            first_time = conv.first_time
        previous_last = (prev_meta.get("last_time") or 0) if resuming else 0
        last_time = max(last_time or 0, previous_last) or None
        self.state.setdefault("conversations", {})[conv.id] = {
            "username": conv.username,
            "count": total,
            "last_time": last_time,
            "name": conv.name,
        }
        meta = conv.to_json()
        meta["message_count"] = total
        meta["first_time"] = first_time
        meta["last_time"] = last_time or conv.last_time
        meta["members"] = (
            [self.schema.contact_name(u) for u in contacts[conv.username].members]
            if conv.username in contacts and contacts[conv.username].is_group
            else []
        )
        (conv_dir / "conversation.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), "utf-8"
        )
        return total

    def _write_index(self, conversations: list[Conversation]) -> None:
        index_path = self.export_root / "index.json"
        items = {c.id: c.to_json() for c in conversations}
        # 续导时保留本次未涉及的其他会话，避免 --chat 把索引裁成单个会话
        if self.incremental and index_path.exists():
            try:
                previous = json.loads(index_path.read_text("utf-8"))
                for item in previous.get("conversations", []):
                    if item.get("id"):
                        items.setdefault(item["id"], item)
            except Exception:
                pass
        ordered = sorted(
            items.values(), key=lambda c: c.get("last_time") or 0, reverse=True
        )
        index_path.write_text(
            json.dumps(
                {"schema": SCHEMA_VERSION, "conversations": ordered},
                ensure_ascii=False,
                indent=2,
            ),
            "utf-8",
        )

    def _write_manifest(self, conversations: list[Conversation]) -> dict:
        manifest = {
            "schema": SCHEMA_VERSION,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "account": {
                "wxid": self.account.wxid,
                "client_version": self.account.client_version,
                "data_root": str(self.account.root),
            },
            "stats": {
                **self.stats,
                "attachments_ok": self.resolver.stats["saved"],
                "attachments_unresolved": self.resolver.stats["unresolved"],
                "attachments_unresolved_by_reason": dict(sorted(
                    self.resolver.reason_stats["unresolved"].items()
                )),
                "attachments_partial_by_reason": dict(sorted(
                    self.resolver.reason_stats["partial"].items()
                )),
            },
            "conversations": [
                {
                    "id": c.id,
                    "name": c.name,
                    "username": c.username,
                    "count": c.message_count,
                }
                for c in conversations
            ],
        }
        (self.export_root / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8"
        )
        return manifest
