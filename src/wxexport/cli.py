from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

from .config import Settings, default_export_dir, default_wechat_root, default_work_dir
from .export import Exporter
from .media import MediaResolver
from .ops.pipeline import detect_current_accounts, prepare, resolve_account
from .preview import serve, write_preview
from .source.discovery import choose_account, discover, pick_account


def _common() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--wechat-root", type=Path, default=default_wechat_root(),
                        help="微信数据根目录；默认按正在运行的客户端选择 3.x/4.x")
    parser.add_argument("--account",
                        help="账号 wxid；省略时自动识别当前登录账号，无法识别再提示选择")
    parser.add_argument("--work-dir", type=Path, default=default_work_dir(),
                        help="工作目录（密钥缓存、明文库）")
    parser.add_argument("--out", type=Path, default=default_export_dir(),
                        help="导出目录")
    parser.add_argument("--key", dest="key_hex", help="手工指定 32/64 位 hex 密钥")
    parser.add_argument("--db-dir", type=Path, help="已解密数据库目录（相对账号根结构）")
    return parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wxexport", description="本地导出微信 3.x/4.x 聊天记录为 JSON"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("detect", parents=[_common()], help="发现账号与数据库")

    keys = sub.add_parser("keys", parents=[_common()], help="从微信进程内存获取密钥")
    keys.add_argument("--no-persist", action="store_true", help="不写入 DPAPI 缓存")

    sub.add_parser("decrypt", parents=[_common()], help="解密数据库到工作目录")

    export = sub.add_parser("export", parents=[_common()], help="导出为 JSON/JSONL")
    export.add_argument("--chat", help="只导出指定会话（名称 / wxid / 会话 ID）")
    export.add_argument("--since", help="起始日期，如 2024-01-01")
    export.add_argument("--no-media", action="store_true", help="不导出附件")
    export.add_argument(
        "--download-stickers", action="store_true",
        help="4.x 本地表情不可用时，从 CDN 下载明文并校验 MD5（需要联网）",
    )
    export.add_argument(
        "--emoticon-key",
        help="4.x 表情缓存离线解密密钥（hex，16/24/32 字节；"
             "也可用环境变量 WXEXPORT_EMOTICON_KEY）",
    )
    export.add_argument(
        "--emoticon-iv",
        help="4.x 表情缓存 CBC IV（hex，16 字节；默认全 0）",
    )
    export.add_argument("--full", action="store_true",
                        help="强制全量重导，清理已有导出和断点")
    export.add_argument("--incremental", action="store_true",
                        help="兼容旧参数；现在默认从断点续导")
    export.add_argument(
        "--json", action="store_true",
        help="stdout 只输出一个 JSON 结果（进度与提示转到 stderr）",
    )
    export.add_argument(
        "--no-official", action="store_true",
        help="不导出公众号/服务号等 official 会话",
    )

    preview = sub.add_parser("preview", parents=[_common()], help="本地预览已导出数据")
    preview.add_argument("--port", type=int, default=8765)
    preview.add_argument("--no-browser", action="store_true")

    clean = sub.add_parser("clean", parents=[_common()],
                           help="清理明文库与密钥缓存")
    clean.add_argument("--keys", action="store_true",
                       help="同时删除 DPAPI 密钥缓存")
    clean.add_argument("--export", action="store_true",
                       help="同时删除导出目录")
    clean.add_argument("--yes", "-y", action="store_true", help="跳过确认")
    return parser


def _settings(args) -> Settings:
    return Settings(
        wechat_root=args.wechat_root,
        work_dir=args.work_dir,
        export_dir=args.out,
        account=args.account,
        key_hex=args.key_hex,
        db_dir=args.db_dir,
        emoticon_key_hex=getattr(args, "emoticon_key", None),
        emoticon_iv_hex=getattr(args, "emoticon_iv", None),
        with_media=not getattr(args, "no_media", False),
        only_chat=getattr(args, "chat", None),
        since=_parse_since(getattr(args, "since", None)),
    )


def _parse_since(value: str | None) -> int | None:
    if not value:
        return None
    if value.isdigit():
        return int(value)
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except ValueError:
        raise SystemExit(f"无法解析日期：{value}")


def _export_result(export_dir: Path, manifest: dict) -> dict:
    """把 manifest 压缩成适合脚本消费的扁平结果。"""
    stats = manifest.get("stats", {})
    return {
        "export_dir": str(export_dir),
        "account": manifest.get("account", {}),
        "generated_at": manifest.get("generated_at"),
        "conversations": stats.get("conversations", 0),
        "messages": stats.get("messages", 0),
        "attachments_ok": stats.get("attachments_ok", 0),
        "attachments_unresolved": stats.get("attachments_unresolved", 0),
        "attachments_unresolved_by_reason": stats.get(
            "attachments_unresolved_by_reason", {}
        ),
        "attachments_partial_by_reason": stats.get(
            "attachments_partial_by_reason", {}
        ),
    }


def _filter_conversations(conversations, only_chat: str | None,
                          no_official: bool):
    if no_official:
        conversations = [c for c in conversations if c.kind != "official"]
    if only_chat:
        needle = only_chat.lower()
        conversations = [
            c for c in conversations
            if needle in {c.name.lower(), c.username.lower(), c.id.lower()}
        ]
    return conversations


def _print_reason_summary(result: dict) -> None:
    unresolved = result.get("attachments_unresolved_by_reason") or {}
    partial = result.get("attachments_partial_by_reason") or {}
    if not unresolved and not partial:
        return
    print("附件状态汇总：")
    for label, counts in (("失败", unresolved), ("部分完成", partial)):
        if not counts:
            continue
        print(f"  {label}：")
        for reason, count in sorted(counts.items(), key=lambda kv: -kv[1]):
            print(f"    {reason}: {count}")


def cmd_detect(args) -> int:
    accounts = discover(args.wechat_root)
    if not accounts:
        print(f"未在 {args.wechat_root} 发现微信数据")
        return 1
    if args.account:
        account = pick_account(accounts, args.account)
        print(json.dumps(account.summary(), ensure_ascii=False, indent=2))
        return 0
    marks: set[str] = set()
    if len(accounts) > 1:
        print("正在识别当前登录的 4.x 账号……", file=sys.stderr)
        marks = detect_current_accounts(accounts)
        if not marks:
            print("未识别到当前登录账号（微信可能未运行）", file=sys.stderr)
    if len(accounts) > 1 and sys.stdin.isatty():
        account = choose_account(accounts, marks)
        info = account.summary()
        if account.wxid in marks:
            info["current"] = True
        print(json.dumps(info, ensure_ascii=False, indent=2))
        print(f"\n后续命令可加 --account {account.wxid}，或省略 --account 交互选择。")
        return 0
    for account in accounts:
        info = account.summary()
        if account.wxid in marks:
            info["current"] = True
        print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


def cmd_keys(args) -> int:
    settings = _settings(args)
    settings.ensure_dirs()
    account = resolve_account(settings)
    prepared = prepare(settings, persist_key=not args.no_persist)
    info = {"wxid": account.wxid, "profile": prepared.profile}
    if prepared.key_hex:
        info["key"] = prepared.key_hex
    elif prepared.account.version == "4.x":
        info["keys_file"] = str(settings.key4_path_for(account.wxid))
    print(json.dumps(info, ensure_ascii=False, indent=2))
    if not args.no_persist:
        print("提示：密钥已写入 DPAPI 缓存，仅当前 Windows 用户可解")
    prepared.schema.close()
    return 0


def cmd_decrypt(args) -> int:
    settings = _settings(args)
    prepared = prepare(settings)
    print(f"明文库目录：{prepared.plain_root}")
    prepared.schema.close()
    return 0


def cmd_export(args) -> int:
    settings = _settings(args)
    settings.ensure_dirs()
    json_mode = getattr(args, "json", False)

    def say(*parts) -> None:
        print(*parts, file=sys.stderr if json_mode else sys.stdout)

    prepared = prepare(settings, log=say)
    account = prepared.account
    schema = prepared.schema

    say("读取会话列表……")
    conversations = schema.conversations(since=settings.since)
    conversations = _filter_conversations(
        conversations, settings.only_chat, args.no_official
    )
    if settings.only_chat and not conversations:
        raise SystemExit(f"未找到会话：{settings.only_chat}")
    say(f"待导出会话：{len(conversations)}")

    if account.version == "4.x":
        from .media.emoticon4 import ENV_IV, ENV_KEY, parse_iv, parse_key
        from .media.resolver4 import MediaResolver4

        key_text = settings.emoticon_key_hex or os.environ.get(ENV_KEY)
        emoticon_key = parse_key(key_text)
        if key_text and emoticon_key is None:
            raise SystemExit(f"无法解析表情密钥：{key_text}")
        iv_text = settings.emoticon_iv_hex or os.environ.get(ENV_IV)
        emoticon_iv = parse_iv(iv_text)
        if iv_text and emoticon_iv is None:
            raise SystemExit(f"无法解析表情 IV：{iv_text}")
        if emoticon_key is None:
            say("提示：未提供 --emoticon-key，4.x 加密表情将保留原始缓存")
        resolver = MediaResolver4(
            account.root, settings.export_dir, schema,
            enabled=not args.no_media, work_dir=settings.work_dir,
            download_stickers=args.download_stickers,
            emoticon_key=emoticon_key, emoticon_iv=emoticon_iv,
        )
    else:
        resolver = MediaResolver(
            account.root, settings.export_dir, schema, enabled=not args.no_media
        )
    state_name = "state4.json" if account.version == "4.x" else "state.json"
    incremental = not args.full
    if args.full:
        say("全量模式：清理已有导出后重新开始")
    elif (settings.export_dir / "conversations").exists():
        say("续导模式：复用已有消息，从中断处继续（--full 强制全量）")
    exporter = Exporter(
        account, schema, settings.export_dir, resolver,
        settings.work_dir / state_name, incremental=incremental,
    )

    bar = {"pct": -1}

    def message_progress(index: int, total: int, conv,
                         done: int, expected: int) -> None:
        if json_mode or not sys.stdout.isatty() or not expected:
            return
        pct = min(100, done * 100 // expected)
        if pct == bar["pct"]:
            return
        bar["pct"] = pct
        sys.stdout.write(
            f"\r[{index}/{total}] {conv.name}  {pct:3d}%  {done}/{expected}   "
        )
        sys.stdout.flush()

    def progress(index: int, total: int, conv, count: int) -> None:
        line = f"[{index}/{total}] {conv.name}：{count} 条"
        if json_mode or not sys.stdout.isatty():
            say(line)
            return
        sys.stdout.write("\r" + line + " " * 24 + "\n")
        sys.stdout.flush()
        bar["pct"] = -1

    manifest = exporter.run(
        conversations, progress=progress, message_progress=message_progress
    )
    write_preview(settings.export_dir)
    schema.close()

    result = _export_result(settings.export_dir, manifest)
    if json_mode:
        print(json.dumps(result, ensure_ascii=False))
        return 0
    print(json.dumps(result, ensure_ascii=False, indent=2))
    _print_reason_summary(result)
    print("完成。运行 `wxexport preview` 打开本地预览。")
    print("安全提示：明文库与导出 JSON 均为未加密文件，用完后可运行 "
          "`wxexport clean` 删除明文库（加 --keys 同时清理密钥缓存）。")
    return 0


def cmd_preview(args) -> int:
    export_root = args.out
    if not (export_root / "index.json").exists():
        raise SystemExit(f"{export_root} 中没有导出数据，请先运行 export")
    write_preview(export_root)
    serve(export_root, port=args.port, open_browser=not args.no_browser)
    return 0


def cmd_clean(args) -> int:
    work_dir = args.work_dir
    targets = [args.work_dir / "plain", args.work_dir / "plain4"]
    targets += sorted(work_dir.glob("media_index4_*.json"))
    if args.keys:
        targets += sorted(work_dir.glob("key*.bin"))
        targets.append(work_dir / "image_key4.bin")
        targets.append(work_dir / "emoticon_key4.bin")
    if args.export:
        targets.append(args.out)
    seen: set[Path] = set()
    existing: list[Path] = []
    for path in targets:
        try:
            key = path.resolve()
        except OSError:
            key = path
        if path.exists() and key not in seen:
            seen.add(key)
            existing.append(path)
    if not existing:
        print("没有可清理的内容。")
        return 0

    def size_of(path: Path) -> int:
        if path.is_file():
            return path.stat().st_size
        total = 0
        for item in path.rglob("*"):
            try:
                total += item.stat().st_size
            except OSError:
                pass
        return total

    print("将删除以下内容：")
    total = 0
    for path in existing:
        size = size_of(path)
        total += size
        print(f"  {path}  ({size / 1048576:.1f} MB)")
    if not args.yes:
        if not sys.stdin.isatty():
            raise SystemExit("非交互环境请加 --yes 确认删除")
        answer = input("确认删除？输入 yes 继续：").strip().lower()
        if answer != "yes":
            print("已取消")
            return 0

    removed = 0
    for path in existing:
        try:
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            removed += 1
        except OSError as exc:
            print(f"删除失败：{path}（{exc}）", file=sys.stderr)
    print(f"已清理 {removed} 项，释放 {total / 1048576:.1f} MB。")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handlers = {
        "detect": cmd_detect,
        "keys": cmd_keys,
        "decrypt": cmd_decrypt,
        "export": cmd_export,
        "preview": cmd_preview,
        "clean": cmd_clean,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
