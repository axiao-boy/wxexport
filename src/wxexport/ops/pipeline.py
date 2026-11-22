"""编排：发现账号 -> 取密钥 -> 解密 -> 建立读取器。"""

from __future__ import annotations

import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..crypto import PROFILES, detect_profile, parse_key, scan_table_names4
from ..key import store as key_store
from ..key.memory import find_key_from_memory
from ..schema.wechat3 import Wechat3Schema
from ..source.discovery import Account, discover, pick_account


@dataclass
class Prepared:
    account: Account
    schema: object
    key_hex: str
    profile: str
    plain_root: Path


def _auto_logged_in4(accounts: list[Account], settings: Settings, log,
                     persist_key: bool) -> Account | None:
    """用进程内存中的逐库密钥判断当前登录的 4.x 账号。"""
    candidates = [account for account in accounts if account.version == "4.x"]
    if not candidates:
        return None
    from ..key.memory4 import capture_keys_multi, save_cache

    log(f"正在识别当前登录的 4.x 账号（{len(candidates)} 个候选）……")
    notices: list[str] = []

    def _quiet(message: str) -> None:
        if not message.startswith("  匹配"):
            notices.append(message)

    captured = capture_keys_multi(
        [account.root for account in candidates], _quiet
    )
    for message in notices:
        log(message)
    best: Account | None = None
    best_score = (0, 0)
    for account in candidates:
        keys = captured.get(account.root) or {}
        score = (
            int("db_storage/message/message_0.db" in keys)
            + int("db_storage/contact/contact.db" in keys),
            len(keys),
        )
        if score > best_score:
            best, best_score = account, score
    if best is None or best_score[1] == 0:
        return None
    log(f"已自动选择当前登录账号：{best.wxid}")
    if persist_key and captured.get(best.root):
        save_cache(settings.key4_path_for(best.wxid), captured[best.root])
    return best


def detect_current_accounts(accounts: list[Account], log=None) -> set[str]:
    """返回当前登录（可从进程内存取到密钥）的 4.x 账号 wxid。"""
    candidates = [account for account in accounts if account.version == "4.x"]
    if not candidates:
        return set()
    from ..key.memory4 import capture_keys_multi

    captured = capture_keys_multi(
        [account.root for account in candidates],
        log or (lambda _message: None),
    )
    return {
        account.wxid for account in candidates
        if captured.get(account.root)
    }


def resolve_account(settings: Settings, log=print,
                    persist_key: bool = True) -> Account:
    accounts = discover(settings.wechat_root)
    if settings.account or len(accounts) <= 1:
        return pick_account(accounts, settings.account, prompt=True)
    auto = _auto_logged_in4(accounts, settings, log, persist_key)
    if auto is not None:
        return auto
    return pick_account(accounts, settings.account, prompt=True)


def _profile_by_name(name: str):
    for profile in PROFILES:
        if profile.name == name:
            return profile
    return PROFILES[0]


def obtain_key(settings: Settings, account: Account, persist: bool = True,
               log=print) -> tuple[bytes, str]:
    target = account.contact_db or account.msg_dbs[0]
    cache = settings.work_dir / "key.bin"

    if settings.key_hex:
        passphrase = parse_key(settings.key_hex)
        profile = detect_profile(passphrase, target)
        if not profile:
            raise SystemExit("提供的密钥无法解密数据库，请检查")
        return passphrase, profile.name

    if settings.db_dir:
        raise SystemExit("使用 --db-dir 时无需密钥")

    cached = key_store.load(cache)
    if cached:
        key_hex, profile_name = cached
        profile = _profile_by_name(profile_name)
        if detect_profile(parse_key(key_hex), target, profiles=(profile,)):
            log(f"使用缓存密钥（{profile_name}）")
            return parse_key(key_hex), profile_name

    log(f"正在从微信进程读取密钥（客户端版本 {account.client_version or '未知'}）……")
    key = find_key_from_memory(target, account.client_version)
    if not key:
        raise SystemExit(
            "未能从微信内存读取密钥。请确认微信已登录并保持运行；"
            "也可用 --key 手工指定 64 位 hex 密钥"
        )
    key_hex = key.hex()
    profile = detect_profile(key, target)
    if not profile:
        raise SystemExit("读取到的密钥无法解密数据库")
    log(f"已找到密钥（{profile.name}）")
    if persist:
        key_store.save(cache, key_hex, profile.name)
    return key, profile.name


def decrypt_all(settings: Settings, account: Account, passphrase: bytes,
                profile_name: str, log=print) -> Path:
    plain_root = settings.plain_dir
    profile = _profile_by_name(profile_name)
    marker_path = plain_root / ".decrypted.json"
    marker = {}
    if marker_path.exists():
        try:
            marker = json.loads(marker_path.read_text("utf-8"))
        except Exception:
            marker = {}

    sources = list(account.msg_dbs) + list(account.media_dbs)
    if account.contact_db:
        sources.append(account.contact_db)

    total = len(sources)
    for index, src in enumerate(sources, 1):
        rel = src.relative_to(account.root).as_posix()
        dst = plain_root / rel
        stat = src.stat()
        record = marker.get(rel)
        if (
            dst.exists()
            and record
            and record.get("size") == stat.st_size
            and record.get("mtime") == int(stat.st_mtime)
        ):
            log(f"[{index}/{total}] 跳过（已解密） {rel}")
            continue
        log(f"[{index}/{total}] 解密 {rel}")
        from ..crypto import decrypt_database

        report = decrypt_database(src, dst, passphrase, profile)
        marker[rel] = {
            "size": stat.st_size,
            "mtime": int(stat.st_mtime),
            "bad_pages": len(report["bad_pages"]),
        }
        if report["bad_pages"]:
            log(f"  警告：{len(report['bad_pages'])} 个坏页")

    marker_path.parent.mkdir(parents=True, exist_ok=True)
    marker_path.write_text(json.dumps(marker, indent=2), "utf-8")
    return plain_root


def prepare(settings: Settings, log=print, persist_key: bool = True) -> Prepared:
    settings.ensure_dirs()
    account = resolve_account(settings, log, persist_key)

    if account.version == "4.x":
        return _prepare4(settings, account, log, persist_key)

    if settings.db_dir:
        plain_root = settings.db_dir
        key_hex, profile_name = "", "external"
    else:
        passphrase, profile_name = obtain_key(settings, account, persist_key, log)
        key_hex = passphrase.hex()
        plain_root = decrypt_all(settings, account, passphrase, profile_name, log)

    schema = Wechat3Schema(account, plain_root)
    return Prepared(
        account=account,
        schema=schema,
        key_hex=key_hex,
        profile=profile_name,
        plain_root=plain_root,
    )


def decrypt_all4(settings: Settings, account: Account, keys: dict,
                 log=print) -> Path:
    """用逐库密钥解密 4.x 库，输出到独立的 plain4 目录。"""
    from ..crypto import decrypt_db4

    plain_root = settings.plain4_dir
    marker_path = plain_root / ".decrypted.json"
    marker: dict = {}
    if marker_path.exists():
        try:
            marker = json.loads(marker_path.read_text("utf-8"))
        except Exception:
            marker = {}

    total = len(keys)
    tasks: list[dict] = []
    for index, rel in enumerate(sorted(keys), 1):
        src = account.root / rel
        if not src.exists():
            continue
        dst = plain_root / rel
        stat = src.stat()
        wal = src.parent / (src.name + "-wal")
        wal_stat = wal.stat() if wal.is_file() else None
        record = marker.get(rel)
        if (
            dst.exists()
            and record
            and record.get("size") == stat.st_size
            and record.get("mtime") == int(stat.st_mtime)
            and record.get("wal_size") == (wal_stat.st_size if wal_stat else None)
            and record.get("wal_mtime") == (
                int(wal_stat.st_mtime) if wal_stat else None
            )
        ):
            log(f"[{index}/{total}] 跳过（已解密） {rel}")
            continue
        info = keys[rel]
        try:
            aes_key = bytes.fromhex(info["aes"])
            mac_key = bytes.fromhex(info["mac"]) if info.get("mac") else None
        except (KeyError, ValueError):
            log(f"[{index}/{total}] 密钥格式异常，跳过 {rel}")
            continue
        tasks.append({
            "index": index, "rel": rel, "src": src, "dst": dst,
            "stat": stat, "wal": wal_stat and wal or None, "wal_stat": wal_stat,
            "aes_key": aes_key, "mac_key": mac_key,
        })

    def record(task: dict, report: dict) -> None:
        rel = task["rel"]
        stat = task["stat"]
        wal_stat = task["wal_stat"]
        if report.get("wal_frames"):
            log(
                f"  合并 WAL：{report['wal_frames']} 帧，"
                f"{report['wal_pages']} 页"
            )
        marker[rel] = {
            "size": stat.st_size,
            "mtime": int(stat.st_mtime),
            "wal_size": wal_stat.st_size if wal_stat else None,
            "wal_mtime": int(wal_stat.st_mtime) if wal_stat else None,
            "bad_pages": len(report["bad_pages"]),
        }
        if report["bad_pages"]:
            log(f"  警告：{len(report['bad_pages'])} 个坏页")

    workers = min(4, os.cpu_count() or 1, len(tasks))
    if workers > 1:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(
                    decrypt_db4, task["src"], task["dst"], task["aes_key"],
                    task["mac_key"], True, None, task["wal"],
                ): task
                for task in tasks
            }
            done = 0
            for future in as_completed(futures):
                task = futures[future]
                done += 1
                try:
                    report = future.result()
                except Exception as exc:
                    log(f"[{done}/{total}] 解密失败 {task['rel']}：{exc}")
                    raise
                log(f"[{done}/{total}] 已解密 {task['rel']}")
                record(task, report)
    else:
        for task in tasks:
            rel = task["rel"]
            log(f"[{task['index']}/{total}] 解密 {rel}")
            show_bar = log is print and sys.stdout.isatty()

            def tick(done: int, pages: int, _rel: str = rel) -> None:
                if show_bar:
                    sys.stdout.write(f"\r  解密 {_rel}  {done * 100 // pages:3d}%")
                    sys.stdout.flush()

            report = decrypt_db4(
                task["src"], task["dst"], task["aes_key"], task["mac_key"],
                progress=tick, wal=task["wal"],
            )
            if show_bar:
                sys.stdout.write("\n")
                sys.stdout.flush()
            record(task, report)

    marker_path.parent.mkdir(parents=True, exist_ok=True)
    marker_path.write_text(json.dumps(marker, indent=2), "utf-8")

    for critical in ("db_storage/message/message_0.db",
                     "db_storage/contact/contact.db"):
        if not (plain_root / critical).exists():
            raise SystemExit(
                f"4.x 关键库 {critical} 未解密，密钥可能不完整；"
                "请在微信登录并保持运行后重试"
            )
    return plain_root


BASE_DBS = (
    "db_storage/contact/contact.db",
    "db_storage/session/session.db",
    "db_storage/message/message_0.db",
)
MESSAGE_SHARD_RE = re.compile(
    r"^db_storage/message/(?:biz_)?message_\d+\.db$"
)


def _base_key_rels(settings: Settings, keys: dict) -> list[str]:
    """按需解密的基础库：联系人、会话、主消息库及附件相关库。"""
    rels = [rel for rel in BASE_DBS if rel in keys]
    if "db_storage/message/message_resource.db" in keys:
        rels.append("db_storage/message/message_resource.db")
    if settings.with_media:
        rels.extend(
            rel for rel in keys
            if rel.startswith("db_storage/media/media_")
            or rel.startswith("db_storage/message/media_")
        )
    return rels


def _select_shards(account: Account, keys: dict, base: list[str],
                   targets: set[str], scan=scan_table_names4
                   ) -> tuple[set[str], set[str]]:
    """返回 (需解密的库, 已定位到的表)。"""
    selected = set(base)
    found: set[str] = set()
    for rel in sorted(keys):
        if found == targets:
            break
        if not MESSAGE_SHARD_RE.match(rel):
            continue
        try:
            aes_key = bytes.fromhex(keys[rel]["aes"])
        except (KeyError, ValueError):
            continue
        hit = scan(account.root / rel, aes_key, targets - found)
        if hit:
            selected.add(rel)
            found |= hit
    return selected, found


def decrypt_needed4(settings: Settings, account: Account, keys: dict,
                    log=print) -> Path:
    """``--chat`` 时只解密命中会话所在的消息分片。

    先解密联系人/会话等小库，把会话名解析成 username；再只读各消息分片的
    schema 前缀定位 ``Msg_<md5>``。任一会话无法定位时回退全量解密。
    """
    from ..schema.wechat4 import Wechat4Schema, _msg_table

    plain_root = settings.plain4_dir
    base = _base_key_rels(settings, keys)
    log(f"按需解密：先解密 {len(base)} 个基础库")
    decrypt_all4(settings, account, {rel: keys[rel] for rel in base}, log)

    schema = Wechat4Schema(account, plain_root)
    try:
        usernames = schema.find_usernames(settings.only_chat or "")
    finally:
        schema.close()
    if not usernames:
        log(f"按需解密：未匹配到“{settings.only_chat}”，回退全量解密")
        return decrypt_all4(settings, account, keys, log)

    targets = {_msg_table(name) for name in usernames}
    selected, found = _select_shards(account, keys, base, targets)
    if found != targets:
        log("按需解密：会话分片定位不完整，回退全量解密")
        return decrypt_all4(settings, account, keys, log)

    selected_keys = {rel: keys[rel] for rel in selected if rel in keys}
    log(
        f"按需解密：会话 {', '.join(sorted(usernames))} → "
        f"解密 {len(selected_keys)}/{len(keys)} 个库"
    )
    return decrypt_all4(settings, account, selected_keys, log)


def _prepare4(settings: Settings, account: Account, log=print,
              persist_key: bool = True) -> Prepared:
    from ..crypto import db_page1_ok
    from ..key.memory4 import capture_keys, load_cache, save_cache
    from ..schema.wechat4 import Wechat4Schema

    if settings.key_hex:
        raise SystemExit("微信 4.x 使用逐库密钥，不支持 --key 手工指定")

    if settings.db_dir:
        plain_root = settings.db_dir
        profile_name = "external"
    else:
        key_path = settings.key4_path_for(account.wxid)
        cached = load_cache(key_path)
        migrated = False
        if not cached and settings.key4_path.exists():
            cached = load_cache(settings.key4_path)
            migrated = bool(cached)
        keys: dict = {}
        for rel, info in cached.items():
            src = account.root / rel
            try:
                aes_key = bytes.fromhex(info["aes"])
            except (KeyError, ValueError):
                continue
            if src.exists() and db_page1_ok(src, aes_key):
                keys[rel] = info

        # 4.x 每个库独立密钥；附件索引库（message_resource/media_0 等）
        # 可能是登录后新建的，缓存里没有也要重新采集。
        all_dbs = [
            path for path in (account.root / "db_storage").rglob("*.db")
            if path.is_file() and path.stat().st_size >= 4096
            and not path.name.endswith("_fts.db")
        ]
        missing = [
            path for path in all_dbs
            if path.relative_to(account.root).as_posix() not in keys
        ]
        if keys and not missing:
            if migrated and persist_key:
                save_cache(key_path, keys)
            log(f"使用缓存的 4.x 逐库密钥（{len(keys)} 个库）")
        else:
            log("正在扫描微信进程内存获取 4.x 逐库密钥……")
            captured = capture_keys(account.root, log)
            if captured:
                keys.update(captured)
                if persist_key:
                    save_cache(key_path, keys)
            if not keys:
                version = account.client_version or "未知"
                raise SystemExit(
                    f"未能获取 4.x 密钥（客户端版本 {version}）。"
                    "请确认微信已登录并保持运行；如仍失败，请以管理员身份运行。"
                    "当前仅在微信 4.2.0.53 验证，升级后内存结构变化可能导致读取失败"
                )
            if missing and not all(
                path.relative_to(account.root).as_posix() in keys
                for path in missing
            ):
                log("警告：部分库未取到密钥，导出可能缺少对应会话")
        plain_root = (
            decrypt_needed4(settings, account, keys, log)
            if settings.only_chat
            else decrypt_all4(settings, account, keys, log)
        )
        profile_name = "wechat4-memscan"

    schema = Wechat4Schema(account, plain_root)
    account.self_username = schema.resolve_self_username()
    return Prepared(
        account=account,
        schema=schema,
        key_hex="",
        profile=profile_name,
        plain_root=plain_root,
    )
