"""编排：发现账号 -> 取密钥 -> 解密 -> 建立读取器。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..crypto import PROFILES, detect_profile, parse_key
from ..key import store as key_store
from ..key.memory import find_key_from_memory
from ..schema.wechat3 import Wechat3Schema
from ..source.discovery import Account, discover, pick_account


@dataclass
class Prepared:
    account: Account
    schema: Wechat3Schema
    key_hex: str
    profile: str
    plain_root: Path


def resolve_account(settings: Settings) -> Account:
    accounts = discover(settings.wechat_root)
    account = pick_account(accounts, settings.account)
    if account.version != "3.x":
        raise SystemExit(
            f"账号 {account.wxid} 是 {account.version} 结构。当前仅支持 3.x 自动导出；"
            "微信 4.2 的密钥无法通过静态内存读取，需要动态注入，暂未启用。"
        )
    return account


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
    account = resolve_account(settings)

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
