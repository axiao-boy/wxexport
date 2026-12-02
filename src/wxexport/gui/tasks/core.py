"""Async adapters around the existing ``wxexport`` core library.

Every function here is a thin presentation-layer wrapper: it calls the same
core functions the CLI uses (``source.discovery``, ``key.memory``,
``key.memory4``, ``key.store``, ``crypto``) but:

* runs blocking / CPU-heavy calls in ``asyncio.to_thread`` so the Flet event
  loop never freezes;
* returns a structured :class:`~wxexport.gui.context.KeyResult` instead of
  raising ``SystemExit``, so the GUI can render success/failure inline.

No core logic is duplicated — only orchestration and error shaping.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from ..context import KeyResult
from ...source.discovery import Account


def _key4_cache_path(work_dir: Path, wxid: str) -> Path:
    """Mirror of ``Settings.key4_path_for`` so GUI reuse the same cache file."""
    safe = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in wxid)
    return work_dir / f"key4.{safe}.bin"


async def discover_accounts(root: Path) -> list[Account]:
    """Scan a WeChat data root and return discovered accounts."""
    from ...source.discovery import discover

    return await asyncio.to_thread(discover, root)


async def is_wechat_running() -> bool:
    """Cheap check whether a WeChat / Weixin process is alive."""
    from ...key.memory import find_pids as find3
    from ...key.memory4 import find_pids as find4

    def _scan() -> bool:
        return bool(find3("WeChat.exe") or find4(("Weixin.exe", "WeChat.exe")))

    return await asyncio.to_thread(_scan)


async def obtain_key3(account: Account, work_dir: Path,
                      persist: bool = True) -> KeyResult:
    """Resolve a 3.x key: DPAPI cache first, then process-memory scan."""
    logs: list[str] = []
    target = account.contact_db or (account.msg_dbs[0] if account.msg_dbs else None)
    if target is None or not Path(target).exists():
        return KeyResult(ok=False, mode="", message="该账号没有可用于校验的数据库",
                         logs=logs)

    def _work() -> KeyResult:
        from ...crypto import detect_profile, parse_key
        from ...key import store as key_store
        from ...key.memory import find_key_from_memory

        cache = work_dir / "key.bin"
        cached = key_store.load(cache)
        if cached:
            key_hex, profile_name = cached
            try:
                from ...crypto import PROFILES
                profile = next((p for p in PROFILES if p.name == profile_name),
                               PROFILES[0])
                if detect_profile(parse_key(key_hex), target, profiles=(profile,)):
                    logs.append(f"使用缓存密钥（{profile_name}）")
                    return KeyResult(ok=True, mode="cache3",
                                     message=f"已获取（DPAPI 缓存 · {profile_name}）",
                                     profile=profile.name, key_hex=key_hex,
                                     logs=logs)
            except Exception:
                pass
            logs.append("缓存密钥校验失败，尝试重新读取内存")

        logs.append(f"正在从微信进程读取密钥（客户端版本 "
                    f"{account.client_version or '未知'}）……")
        try:
            key = find_key_from_memory(target, account.client_version)
        except PermissionError as exc:
            return KeyResult(ok=False, mode="",
                             message=f"权限不足：{exc}", logs=logs)
        except RuntimeError as exc:
            return KeyResult(ok=False, mode="", message=str(exc), logs=logs)
        except Exception as exc:  # noqa: BLE001 — surface any scan failure
            return KeyResult(ok=False, mode="",
                             message=f"读取内存失败：{exc}", logs=logs)
        if not key:
            return KeyResult(
                ok=False, mode="",
                message="未能从微信内存读取密钥。请确认微信已登录并保持运行，"
                        "也可在下方手工粘贴 64 位 hex 密钥。",
                logs=logs)
        profile = detect_profile(key, target)
        if not profile:
            return KeyResult(ok=False, mode="",
                             message="读取到的密钥无法解密数据库首页", logs=logs)
        key_hex = key.hex()
        logs.append(f"已找到密钥（{profile.name}）")
        if persist:
            try:
                work_dir.mkdir(parents=True, exist_ok=True)
                key_store.save(cache, key_hex, profile.name)
                logs.append("已用 DPAPI 缓存密钥")
            except Exception as exc:  # noqa: BLE001
                logs.append(f"缓存失败（不影响本次使用）：{exc}")
        return KeyResult(ok=True, mode="memory3",
                         message=f"已获取（进程内存 · {profile.name}）",
                         profile=profile.name, key_hex=key_hex, logs=logs)

    return await asyncio.to_thread(_work)


async def test_manual_key3(account: Account, key_hex: str) -> KeyResult:
    """Validate a user-pasted 3.x hex key against the account's databases."""
    target = account.contact_db or (account.msg_dbs[0] if account.msg_dbs else None)
    if target is None or not Path(target).exists():
        return KeyResult(ok=False, mode="manual3",
                         message="该账号没有可用于校验的数据库")

    def _work() -> KeyResult:
        from ...crypto import DecryptError, detect_profile, parse_key
        try:
            passphrase = parse_key(key_hex)
        except DecryptError as exc:
            return KeyResult(ok=False, mode="manual3", message=str(exc))
        profile = detect_profile(passphrase, target)
        if not profile:
            return KeyResult(ok=False, mode="manual3",
                             message="密钥无法解密数据库首页，请检查后重试")
        return KeyResult(ok=True, mode="manual3",
                         message=f"密钥有效（{profile.name}）",
                         profile=profile.name, key_hex=key_hex)

    return await asyncio.to_thread(_work)


async def obtain_key4(account: Account, work_dir: Path,
                      persist: bool = True) -> KeyResult:
    """Resolve 4.x per-database keys: DPAPI cache first, then memory scan."""
    from ...key.memory4 import version_note

    logs: list[str] = []
    note = version_note(account.client_version)
    if note:
        logs.append(note)

    def _work() -> KeyResult:
        from ...crypto import db_page1_ok
        from ...key.memory4 import capture_keys, load_cache, save_cache

        key_path = _key4_cache_path(work_dir, account.wxid)
        keys: dict[str, dict] = {}
        cached = load_cache(key_path)
        for rel, info in cached.items():
            src = account.root / rel
            try:
                aes_key = bytes.fromhex(info["aes"])
            except (KeyError, ValueError):
                continue
            if src.exists() and db_page1_ok(src, aes_key):
                keys[rel] = info
        if keys:
            logs.append(f"使用缓存的 4.x 逐库密钥（{len(keys)} 个库）")

        all_dbs = [
            p for p in (account.root / "db_storage").rglob("*.db")
            if p.is_file() and p.stat().st_size >= 4096
            and not p.name.endswith("_fts.db")
        ]
        have = {p.relative_to(account.root).as_posix() for p in all_dbs}
        missing = [r for r in have if r not in keys]

        scanned = False
        if not keys or missing:
            scanned = True
            logs.append("正在扫描微信进程内存获取 4.x 逐库密钥……")
            captured = capture_keys(account.root, logs.append)
            if captured:
                keys.update(captured)
                logs.append(f"本次扫描匹配 {len(captured)} 个库")
                if persist:
                    try:
                        work_dir.mkdir(parents=True, exist_ok=True)
                        save_cache(key_path, keys)
                        logs.append("已用 DPAPI 缓存逐库密钥")
                    except Exception as exc:  # noqa: BLE001
                        logs.append(f"缓存失败（不影响本次使用）：{exc}")
            still_missing = [r for r in have if r not in keys]
            if still_missing:
                logs.append(f"警告：仍有 {len(still_missing)} 个库未取到密钥，"
                            "导出可能缺少对应会话")

        if not keys:
            version = account.client_version or "未知"
            return KeyResult(
                ok=False, mode="", logs=logs,
                message=f"未能获取 4.x 密钥（客户端版本 {version}）。"
                        "请确认微信已登录并保持运行，必要时以管理员身份运行。",
            )
        return KeyResult(
            ok=True,
            mode="cache4" if not scanned else "memory4",
            message=f"已获取 {len(keys)} 个库的密钥",
            keys4=keys, logs=logs,
        )

    return await asyncio.to_thread(_work)


async def set_db_dir(account: Account, db_dir: Path) -> KeyResult:
    """Accept a pre-decrypted database directory (the ``--db-dir`` mode)."""
    if not db_dir.exists() or not db_dir.is_dir():
        return KeyResult(ok=False, mode="dbdir",
                         message=f"目录不存在：{db_dir}")
    return KeyResult(
        ok=True, mode="dbdir",
        message=f"已选择明文库目录（{len(list(db_dir.glob('*.db')))} 个 .db）",
        db_dir=db_dir,
    )


async def save_key3_cache(account: Account, work_dir: Path,
                          key_hex: str, profile_name: str) -> bool:
    """Best-effort persist of a validated 3.x key to the DPAPI cache."""
    def _work() -> bool:
        from ...key import store as key_store
        try:
            work_dir.mkdir(parents=True, exist_ok=True)
            key_store.save(work_dir / "key.bin", key_hex, profile_name)
            return True
        except Exception:
            return False

    return await asyncio.to_thread(_work)


def _parse_since(s: str) -> int | None:
    """Lenient parse of a YYYY-MM-DD string to a unix timestamp.

    Returns ``None`` for empty / invalid input (never raises) so a typo in
    the date field never blocks the conversation listing.
    """
    s = (s or "").strip()
    if not s:
        return None
    from datetime import datetime
    try:
        return int(datetime.strptime(s, "%Y-%m-%d").timestamp())
    except ValueError:
        return None


async def prepare_conversations(ctx) -> tuple[list, Path, object, list[str]]:
    """Decrypt databases (if needed) and enumerate conversations.

    Returns ``(conversations, plain_root, schema, logs)``. Heavy I/O runs in
    a worker thread; the caller stores the results back onto ``ctx``.
    """
    from ...config import Settings

    acc = ctx.selected
    key = ctx.key
    logs: list[str] = []
    since_text = ctx.config.since if ctx.config is not None else ""

    def _work() -> tuple[list, Path, object]:
        settings = Settings(
            wechat_root=ctx.wechat_root,
            work_dir=ctx.work_dir,
            db_dir=key.db_dir if key.mode == "dbdir" else None,
        )
        settings.ensure_dirs()

        if key.mode == "dbdir":
            plain_root = key.db_dir
        elif acc.version == "4.x":
            from ...ops.pipeline import decrypt_all4
            plain_root = decrypt_all4(settings, acc, key.keys4, logs.append)
        else:
            from ...crypto import parse_key
            from ...ops.pipeline import decrypt_all
            passphrase = parse_key(key.key_hex)
            plain_root = decrypt_all(settings, acc, passphrase,
                                     key.profile, logs.append)

        if acc.version == "4.x":
            from ...schema.wechat4 import Wechat4Schema
            schema = Wechat4Schema(acc, plain_root)
        else:
            from ...schema.wechat3 import Wechat3Schema
            schema = Wechat3Schema(acc, plain_root)

        conversations = schema.conversations(since=_parse_since(since_text))
        return conversations, plain_root, schema

    conversations, plain_root, schema = await asyncio.to_thread(_work)
    return conversations, plain_root, schema, logs


def _write_bundle(export_dir: Path) -> None:
    """Merge per-conversation JSONL + meta into a single ``export.json``.

    The bundle mirrors the on-disk layout of ``export_dir``: each conversation's
    ``conversation.json`` meta is augmented with an inline ``messages`` list
    read line-by-line from ``messages.jsonl``. The original JSONL files are kept
    on disk so the HTML preview keeps working — ``export.json`` is purely a
    convenience single-file artifact for users who picked "JSON Bundle".

    Best-effort on missing files: incremental / cancelled exports can leave a
    partial directory tree, and a single missing conversation must never abort
    the whole export. A missing ``index.json`` (nothing exported yet) is a no-op.
    """
    index_path = export_dir / "index.json"
    if not index_path.exists():
        return
    try:
        index = json.loads(index_path.read_text("utf-8"))
    except (OSError, ValueError):
        return

    manifest_path = export_dir / "manifest.json"
    manifest: dict = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text("utf-8"))
        except (OSError, ValueError):
            manifest = {}

    conversations = []
    conv_root = export_dir / "conversations"
    for item in index.get("conversations", []):
        cid = item.get("id")
        if not cid:
            continue
        conv_dir = conv_root / cid

        meta: dict = dict(item)  # start from index meta (id/name/...)
        meta_path = conv_dir / "conversation.json"
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text("utf-8"))
            except (OSError, ValueError):
                pass

        messages: list[dict] = []
        msg_path = conv_dir / "messages.jsonl"
        if msg_path.exists():
            try:
                with open(msg_path, encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            messages.append(json.loads(line))
                        except ValueError:
                            # skip a corrupt line rather than lose the bundle
                            continue
            except OSError:
                pass

        meta["messages"] = messages
        conversations.append(meta)

    bundle = {
        "schema": manifest.get("schema") or index.get("schema"),
        "generated_at": manifest.get("generated_at"),
        "account": manifest.get("account"),
        "conversations": conversations,
    }
    (export_dir / "export.json").write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2), "utf-8"
    )


async def run_export(ctx) -> dict:
    """Run the export in a worker thread, streaming progress into ctx.run_state.

    Reuses ``ctx.schema`` / ``ctx.plain_root`` prepared by the config page (M3)
    so databases are never decrypted twice. Filters conversations by
    ``ctx.selected_ids`` and wires ``cancel_check`` to the run-state cancel
    event so the page can request a graceful, resumable stop.

    Returns the manifest dict on success; sets ``ctx.run_state.cancelled``
    when the user cancelled, or lets the exception propagate on failure.
    """
    from ...export.exporter import Exporter
    from ...preview import write_preview

    rs = ctx.run_state
    acc = ctx.selected
    schema = ctx.schema
    cfg = ctx.config

    def _log(msg: str) -> None:
        rs.logs.append(msg)

    def _progress(index: int, total: int, conv, count: int) -> None:
        rs.conv_index = index
        rs.conv_total = total
        rs.current_conv = conv.name
        rs.msg_done = 0
        rs.msg_expected = 0
        rs.stage = f"导出会话 [{index}/{total}] {conv.name}"
        _log(f"[{index}/{total}] {conv.name}：{count:,} 条")

    def _message_progress(conv_index: int, conv_total: int, conv,
                          done: int, expected: int) -> None:
        rs.conv_index = conv_index
        rs.conv_total = conv_total
        rs.current_conv = conv.name
        rs.msg_done = done
        rs.msg_expected = expected

    def _work() -> dict:
        selected = [c for c in ctx.conversations
                    if c.id in ctx.selected_ids]
        rs.conv_total = len(selected)
        rs.stage = f"准备导出 {len(selected)} 个会话…"
        _log(f"待导出会话：{len(selected)}（输出目录：{cfg.out_dir}）")

        if acc.version == "4.x":
            from ...media.resolver4 import MediaResolver4
            resolver = MediaResolver4(
                acc.root, cfg.out_dir, schema,
                enabled=cfg.with_media, work_dir=ctx.work_dir,
                download_stickers=cfg.download_stickers,
                emoticon_key=None, emoticon_iv=None,
            )
        else:
            from ...media.resolver import MediaResolver
            resolver = MediaResolver(
                acc.root, cfg.out_dir, schema, enabled=cfg.with_media)

        state_name = "state4.json" if acc.version == "4.x" else "state.json"
        incremental = not cfg.full
        if cfg.full:
            _log("全量模式：清理已有导出后重新开始")
        elif (cfg.out_dir / "conversations").exists():
            _log("续导模式：复用已有消息，从中断处继续")
        exporter = Exporter(
            acc, schema, cfg.out_dir, resolver,
            ctx.work_dir / state_name, incremental=incremental,
        )
        manifest = exporter.run(
            selected, progress=_progress,
            message_progress=_message_progress,
            cancel_check=rs.cancel_event.is_set,
        )
        rs.cancelled = bool(exporter.cancelled)
        write_preview(cfg.out_dir)
        _log("写入预览 index.html")
        if cfg.format == "json":
            _write_bundle(cfg.out_dir)
            _log("已生成单文件 export.json（JSONL 仍保留以供预览）")
        return manifest

    try:
        return await asyncio.to_thread(_work)
    finally:
        # Release the plaintext-DB reader once the export (or its failure) is
        # done; the config page rebuilds it on "重新加载" if the user retries.
        try:
            schema.close()
        except Exception:  # noqa: BLE001
            pass


def open_preview(export_dir: Path) -> str:
    """Serve the exported preview on a free localhost port and open the browser.

    The HTTP server runs in a daemon thread so it never blocks the GUI and
    dies with the process. Returns the served URL.
    """
    import socket
    import threading

    from ...preview import serve, write_preview

    write_preview(export_dir)  # idempotent; ensures index.html is present

    def _free_port(start: int = 8765) -> int:
        for port in range(start, start + 50):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind(("127.0.0.1", port))
                    return port
                except OSError:
                    continue
        return start

    port = _free_port()
    url = f"http://127.0.0.1:{port}/index.html"
    threading.Thread(
        target=serve, args=(export_dir,),
        kwargs={"port": port, "open_browser": True},
        daemon=True,
    ).start()
    return url
