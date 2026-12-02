"""Page builders for each step of the export wizard.

All five wizard steps (``detect``, ``account``, ``config``, ``run``,
``preview``) plus the ``settings`` page now have real implementations.

Every builder receives the shared :class:`~wxexport.gui.context.GuiContext`
so pages can read/write wizard state and trigger navigation.
"""

from __future__ import annotations

import flet as ft

from .. import theme
from ..context import GuiContext
from ...source.discovery import Account

# (key, title, description) — order matches the left navigation rail.
_STEPS = [
    ("detect", "① 检测账号", "自动发现本机已登录的微信 3.x / 4.x 客户端"),
    ("account", "② 账号与密钥", "从运行中的微信进程内存获取数据库密钥"),
    ("config", "③ 导出配置", "选择会话、输出目录与导出选项"),
    ("run", "④ 执行导出", "后台解密导出，实时进度、可取消、可续跑"),
    ("preview", "⑤ 预览结果", "查看导出的聊天记录"),
]


def step_keys() -> list[str]:
    """Return the ordered list of step keys."""
    return [key for key, _, _ in _STEPS]


def step_title(key: str) -> str:
    """Return the display title for a step key."""
    for k, title, _ in _STEPS:
        if k == key:
            return title
    raise KeyError(key)


def human_size(num_bytes: float) -> str:
    """Format a byte count as a human-readable string."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024:
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} PB"


def account_subtitle(account: Account) -> str:
    """One-line summary for an account card."""
    total = sum(p.stat().st_size for p in account.msg_dbs)
    parts = [
        account.version,
        f"{len(account.msg_dbs)} 个消息库",
        human_size(total),
    ]
    if account.client_version:
        parts.append(f"微信 {account.client_version}")
    return "  ·  ".join(parts)


KIND_LABEL = {"private": "私聊", "group": "群聊", "official": "公众号"}


def format_ts(ts: int | None) -> str:
    """Format a unix-second timestamp as a local date-time string."""
    if not ts:
        return "—"
    from datetime import datetime
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except (OSError, ValueError, OverflowError):
        return "—"


def _placeholder(key: str) -> ft.Control:
    title = step_title(key)
    desc = next(d for k, _, d in _STEPS if k == key)
    return ft.Container(
        content=ft.Column(
            [
                ft.Text(title, size=24, weight=ft.FontWeight.BOLD,
                        color=theme.COLOR_TEXT),
                ft.Text(desc, color=theme.COLOR_TEXT_MUTED),
                ft.Container(height=theme.SPACING_LG),
                ft.Card(
                    content=ft.Container(
                        content=ft.Column(
                            [
                                ft.Row(
                                    [
                                        ft.Icon(ft.Icons.CONSTRUCTION,
                                                color=theme.COLOR_PRIMARY, size=28),
                                        ft.Text("此页面开发中", size=16,
                                                weight=ft.FontWeight.W_500),
                                    ],
                                    spacing=theme.SPACING_SM,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                ),
                                ft.Text(
                                    "工程骨架已就绪，此步骤的真实功能将在后续里程碑接入。",
                                    color=theme.COLOR_TEXT_MUTED,
                                ),
                            ],
                            spacing=theme.SPACING_SM,
                        ),
                        padding=ft.Padding.only(
                            left=theme.SPACING_LG, top=theme.SPACING_LG,
                            right=theme.SPACING_LG, bottom=theme.SPACING_LG,
                        ),
                    ),
                    margin=ft.Margin.only(top=theme.SPACING_MD),
                ),
            ],
            spacing=theme.SPACING_XS,
            scroll=ft.ScrollMode.AUTO,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG, top=theme.SPACING_LG,
            right=theme.SPACING_LG, bottom=theme.SPACING_LG,
        ),
        expand=True,
    )


def build_page(key: str, ctx: GuiContext) -> ft.Control:
    """Return the Control tree for a given step key."""
    if key == "detect":
        from .detect import build as _build
        return _build(ctx)
    if key == "account":
        from .account import build as _build
        return _build(ctx)
    if key == "config":
        from .config import build as _build
        return _build(ctx)
    if key == "run":
        from .run import build as _build
        return _build(ctx)
    if key == "preview":
        from .preview import build as _build
        return _build(ctx)
    if key == "settings":
        from .settings import build as _build
        return _build(ctx)
    if key == "welcome":
        from .welcome import build as _build
        return _build(ctx)
    if key == "av_guide":
        from .av_guide import build as _build
        return _build(ctx)
    return _placeholder(key)
