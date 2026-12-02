"""① Detect page: discover local WeChat accounts and pick one."""

from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft

from .. import theme
from ..context import GuiContext
from ...source.discovery import Account
from ..tasks import core as tasks
from ..widgets import common
from . import account_subtitle, step_title


_DESC = "自动发现本机已登录的微信 3.x / 4.x 客户端"


def _version_badge(version: str) -> ft.Control:
    color = theme.COLOR_PRIMARY if version == "4.x" else theme.COLOR_SUCCESS
    return ft.Container(
        content=ft.Text(version, size=11, weight=ft.FontWeight.BOLD,
                        color=ft.Colors.WHITE),
        bgcolor=color,
        padding=ft.Padding.only(left=6, top=2, right=6, bottom=2),
        border_radius=theme.RADIUS_SM,
    )


def _account_tile(ctx: GuiContext, account: Account) -> ft.Control:
    selected = ctx.selected is not None and ctx.selected.wxid == account.wxid
    return ft.Container(
        content=ft.ListTile(
            leading=ft.Icon(
                ft.Icons.ACCOUNT_CIRCLE,
                color=theme.COLOR_PRIMARY if selected else theme.COLOR_TEXT_MUTED,
                size=32,
            ),
            title=ft.Row(
                [
                    ft.Text(account.wxid, weight=ft.FontWeight.W_600,
                            color=theme.COLOR_TEXT, expand=True),
                    _version_badge(account.version),
                ],
                spacing=theme.SPACING_SM,
            ),
            subtitle=ft.Column(
                [
                    ft.Text(account_subtitle(account),
                            color=theme.COLOR_TEXT_MUTED, size=12),
                    ft.Text(str(account.root), color=theme.COLOR_TEXT_MUTED,
                            size=11, selectable=True),
                ],
                spacing=2,
            ),
            trailing=(ft.Icon(ft.Icons.CHECK_CIRCLE, color=theme.COLOR_PRIMARY)
                      if selected else None),
            selected=selected,
            on_click=lambda _e, acc=account: _select(ctx, acc),
        ),
        bgcolor=(ft.Colors.with_opacity(0.06, theme.COLOR_PRIMARY)
                 if selected else theme.COLOR_SURFACE),
        border=common.border_all(
            theme.COLOR_PRIMARY if selected else theme.COLOR_BORDER),
        border_radius=theme.RADIUS_MD,
        margin=ft.Margin.only(bottom=theme.SPACING_SM),
    )


def _select(ctx: GuiContext, account: Account) -> None:
    ctx.selected = account
    ctx.key = None  # switching account invalidates any resolved key
    ctx.rerender()


async def _scan(ctx: GuiContext) -> None:
    ctx.detect_busy = True
    ctx.detect_error = ""
    ctx.detect_scanned = True
    ctx.rerender()
    try:
        accounts = await tasks.discover_accounts(ctx.wechat_root)
        ctx.accounts = accounts
        if ctx.selected and not any(
                a.wxid == ctx.selected.wxid for a in accounts):
            ctx.selected = None
        if ctx.selected is None and accounts:
            ctx.selected = accounts[0]
    except Exception as exc:  # noqa: BLE001 — surface to UI
        ctx.detect_error = str(exc)
    finally:
        ctx.detect_busy = False
        ctx.rerender()


async def _browse(ctx: GuiContext) -> None:
    if ctx.file_picker is None:
        ctx.toast("文件选择器不可用，请手动粘贴目录路径", theme.COLOR_ERROR)
        return
    initial = (str(ctx.wechat_root)
               if ctx.wechat_root.exists() else None)
    path = await asyncio.to_thread(
        ctx.file_picker.get_directory_path,
        dialog_title="选择微信数据目录",
        initial_directory=initial,
    )
    if path:
        ctx.wechat_root = Path(path)
        await _scan(ctx)


def build(ctx: GuiContext) -> ft.Control:
    root_field = ft.TextField(
        value=str(ctx.wechat_root),
        label="微信数据目录",
        hint_text="例如 C:\\Users\\你\\Documents\\WeChat Files",
        expand=True,
        on_change=lambda e: setattr(ctx, "wechat_root",
                                    Path(e.control.value or ".")),
    )

    header = ft.Column(
        [
            ft.Text(step_title("detect"), size=24, weight=ft.FontWeight.BOLD,
                    color=theme.COLOR_TEXT),
            ft.Text(_DESC, color=theme.COLOR_TEXT_MUTED),
        ],
        spacing=theme.SPACING_XS,
    )

    root_row = ft.Row(
        [
            root_field,
            ft.OutlinedButton(
                "浏览", icon=ft.Icons.FOLDER_OPEN,
                on_click=lambda _e: ctx.page.run_task(_browse(ctx)),
            ),
            ft.FilledButton(
                "刷新", icon=ft.Icons.REFRESH,
                on_click=lambda _e: ctx.page.run_task(_scan(ctx)),
            ),
        ],
        spacing=theme.SPACING_SM,
    )

    status: ft.Control
    if ctx.detect_busy:
        status = ft.Row(
            [ft.ProgressRing(width=18, height=18, stroke_width=2),
             ft.Text("正在扫描本机微信数据目录…", color=theme.COLOR_TEXT_MUTED)],
            spacing=theme.SPACING_SM,
        )
    elif ctx.detect_error:
        status = ft.Row(
            [ft.Icon(ft.Icons.ERROR_OUTLINE, color=theme.COLOR_ERROR),
             ft.Text(ctx.detect_error, color=theme.COLOR_ERROR)],
            spacing=theme.SPACING_SM,
        )
    else:
        status = ft.Container(height=0)

    body: ft.Control
    if not ctx.detect_busy and not ctx.accounts and not ctx.detect_error:
        body = ft.Card(
            content=ft.Container(
                content=ft.Column(
                    [
                        ft.Icon(ft.Icons.SEARCH_OFF, size=36,
                                color=theme.COLOR_TEXT_MUTED),
                        ft.Text("未检测到微信账号", weight=ft.FontWeight.W_600),
                        ft.Text(
                            "请先登录 PC 微信并保持运行；若数据在非默认位置，"
                            "可在上方修改「微信数据目录」后刷新。",
                            color=theme.COLOR_TEXT_MUTED,
                        ),
                    ],
                    spacing=theme.SPACING_SM,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=ft.Padding.only(
                    left=theme.SPACING_LG, top=theme.SPACING_XL,
                    right=theme.SPACING_LG, bottom=theme.SPACING_XL),
                alignment=common.ALIGN_CENTER,
            ),
            margin=ft.Margin.only(top=theme.SPACING_MD),
        )
    else:
        tiles = [_account_tile(ctx, a) for a in ctx.accounts]
        body = ft.ListView(
            controls=tiles,
            expand=True,
            spacing=0,
            padding=ft.Padding.only(top=theme.SPACING_SM),
        )

    next_btn = ft.FilledButton(
        "下一步：账号与密钥",
        icon=ft.Icons.ARROW_FORWARD,
        disabled=ctx.selected is None,
        on_click=lambda _e: ctx.go(1),
    )
    footer = ft.Row(
        [next_btn,
         ft.Text(f"共 {len(ctx.accounts)} 个账号" if ctx.accounts else "",
                 color=theme.COLOR_TEXT_MUTED, size=12)],
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
    )

    # Auto-scan once on first load (guarded so an empty result does not
    # trigger an endless rebuild→rescan loop).
    if not ctx.detect_scanned and not ctx.detect_busy:
        ctx.page.run_task(_scan(ctx))

    return ft.Container(
        content=ft.Column(
            [header, root_row, status, ft.Container(content=body, expand=True),
             footer],
            spacing=theme.SPACING_MD,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG, top=theme.SPACING_LG,
            right=theme.SPACING_LG, bottom=theme.SPACING_LG,
        ),
        expand=True,
    )
