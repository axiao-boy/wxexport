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

    def run(self, conversations: list[Conversation], progress=None,
            message_progress=None) -> dict:
        conv_root = self.export_root / "conversations"
        if not self.incremental and conv_root.exists():
            shutil.rmtree(conv_root)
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

        prev = self.state.get("conversations", {}).get(conv.id, {})
        since = prev.get("last_time") if self.incremental else None
        seq = prev.get("count", 0) if self.incremental and messages_path.exists() else 0
        mode = "a" if self.incremental and messages_path.exists() else "w"

        contacts = self.contacts
        self_wxid = getattr(self.account, "self_username", None) or self.account.wxid
        count = 0
        first_time = None
        last_time = None
        expected = conv.message_count or 0
        step = max(1, expected // 100) if expected else 0
        with open(messages_path, mode, encoding="utf-8") as fh:
            for raw in self.schema.iter_messages(conv.username, since):
                seq += 1
                if first_time is None:
                    first_time = raw.create_time
                last_time = raw.create_time
                message = normalize(raw, conv, contacts, self_wxid, seq)
                self.resolver.resolve(message, raw, media_dir)
                fh.write(json.dumps(message.to_json(), ensure_ascii=False) + "\n")
                count += 1
                if (message_progress and step
                        and (seq % step == 0 or seq >= expected)):
                    message_progress(
                        conv_index, conv_total, conv, seq, expected
                    )

        total = seq if self.incremental else count
        self.stats["messages"] += count
        self.state.setdefault("conversations", {})[conv.id] = {
            "username": conv.username,
            "count": total,
            "last_time": last_time or prev.get("last_time"),
            "name": conv.name,
        }
        meta = conv.to_json()
        meta["message_count"] = total
        meta["first_time"] = first_time or conv.first_time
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
        items = [c.to_json() for c in conversations]
        items.sort(key=lambda c: c["last_time"] or 0, reverse=True)
        (self.export_root / "index.json").write_text(
            json.dumps(
                {"schema": SCHEMA_VERSION, "conversations": items},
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
