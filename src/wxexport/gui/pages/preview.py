"""⑤ Preview page: open the exported chat history in the system browser.

Flet 1.1.4 does not ship ``ft.WebView`` on desktop, so the preview is served
on a local localhost port (reusing ``wxexport.preview``, the same server the
CLI's ``wxexport preview`` uses) and opened in the system default browser.
The server URL is cached on the context so repeated clicks reopen the same
running server instead of spawning a new one.
"""

from __future__ import annotations

import json
import os
import webbrowser

import flet as ft

from .. import theme
from ..context import GuiContext
from ..tasks import core as tasks
from ..widgets import common
from . import step_title

_DESC = "在浏览器中查看导出的聊天记录，或打开输出目录"


def _load_manifest(ctx: GuiContext) -> dict:
    """Prefer the in-memory manifest from the last run; else read the file."""
    if ctx.run_state.manifest:
        return ctx.run_state.manifest
    if ctx.config is not None:
        path = ctx.config.out_dir / "manifest.json"
        if path.exists():
            try:
                return json.loads(path.read_text("utf-8"))
            except Exception:  # noqa: BLE001
                return {}
    return {}


def _has_data(ctx: GuiContext) -> bool:
    return ctx.config is not None and (ctx.config.out_dir / "index.json").exists()


def _open_preview(ctx: GuiContext) -> None:
    cfg = ctx.config
    if ctx.preview_url and ctx.preview_dir == cfg.out_dir:
        webbrowser.open(ctx.preview_url)
        ctx.toast(f"已打开预览：{ctx.preview_url}", theme.COLOR_SUCCESS)
        return
    try:
        url = tasks.open_preview(cfg.out_dir)
    except Exception as exc:  # noqa: BLE001
        ctx.toast(f"打开预览失败：{exc}", theme.COLOR_ERROR)
        return
    ctx.preview_url = url
    ctx.preview_dir = cfg.out_dir
    ctx.toast(f"已在浏览器打开预览：{url}", theme.COLOR_SUCCESS)


def _open_out_dir(ctx: GuiContext) -> None:
    try:
        os.startfile(str(ctx.config.out_dir))  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001
        ctx.toast(f"无法打开目录：{exc}", theme.COLOR_ERROR)


def _guard(ctx: GuiContext, title: str, body: str, back_index: int) -> ft.Control:
    return ft.Container(
        content=ft.Column(
            [
                ft.Text(step_title("preview"), size=24, weight=ft.FontWeight.BOLD,
                        color=theme.COLOR_TEXT),
                ft.Text(_DESC, color=theme.COLOR_TEXT_MUTED),
                ft.Container(height=theme.SPACING_XL),
                ft.Card(
                    content=ft.Container(
                        content=ft.Column(
                            [
                                ft.Icon(ft.Icons.PAGEVIEW_OUTLINED, size=36,
                                        color=theme.COLOR_TEXT_MUTED),
                                ft.Text(title, weight=ft.FontWeight.W_600),
                                ft.Text(body, color=theme.COLOR_TEXT_MUTED),
                                ft.FilledButton(
                                    "返回上一步", icon=ft.Icons.ARROW_BACK,
                                    on_click=lambda _e: ctx.go(back_index)),
                            ],
                            spacing=theme.SPACING_SM,
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        padding=ft.Padding.only(
                            left=theme.SPACING_LG, top=theme.SPACING_XL,
                            right=theme.SPACING_LG, bottom=theme.SPACING_XL),
                        alignment=common.ALIGN_CENTER,
                    )),
            ],
            spacing=theme.SPACING_XS,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG, top=theme.SPACING_LG,
            right=theme.SPACING_LG, bottom=theme.SPACING_LG),
        expand=True,
    )


def _stat_chip(label: str, value: str, color: str) -> ft.Control:
    return ft.Container(
        content=ft.Column(
            [ft.Text(value, size=22, weight=ft.FontWeight.BOLD, color=color),
             ft.Text(label, size=11, color=theme.COLOR_TEXT_MUTED)],
            spacing=2, horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.only(left=16, top=10, right=16, bottom=10),
        bgcolor="#f9fafb", border_radius=theme.RADIUS_SM,
    )


def build(ctx: GuiContext) -> ft.Control:
    if ctx.config is None:
        return _guard(ctx, "尚未配置导出",
                      "请先在「导出配置」页选择会话并设置输出目录。", 2)
    if not _has_data(ctx):
        return _guard(ctx, "暂无导出数据",
                      "请先在「执行导出」页完成一次导出。", 3)

    manifest = _load_manifest(ctx)
    stats = manifest.get("stats") or {}
    account = manifest.get("account") or {}
    chips = [
        _stat_chip("会话", f"{stats.get('conversations', 0):,}", theme.COLOR_TEXT),
        _stat_chip("消息", f"{stats.get('messages', 0):,}", theme.COLOR_TEXT),
        _stat_chip("附件成功", f"{stats.get('attachments_ok', 0):,}",
                   theme.COLOR_SUCCESS),
        _stat_chip("未解析", f"{stats.get('attachments_unresolved', 0):,}",
                   theme.COLOR_WARNING),
    ]

    header = ft.Column(
        [
            ft.Text(step_title("preview"), size=24, weight=ft.FontWeight.BOLD,
                    color=theme.COLOR_TEXT),
            ft.Text(_DESC, color=theme.COLOR_TEXT_MUTED),
        ],
        spacing=theme.SPACING_XS,
    )

    info = ft.Text(
        f"账号：{account.get('wxid', '—')}    输出目录：{ctx.config.out_dir}",
        size=11, color=theme.COLOR_TEXT_MUTED, selectable=True)

    summary = ft.Card(
        content=ft.Container(
            content=ft.Column(
                [
                    ft.Row(
                        [ft.Icon(ft.Icons.FACT_CHECK, color=theme.COLOR_PRIMARY,
                                 size=26),
                         ft.Text("导出结果", size=16, weight=ft.FontWeight.W_600,
                                 color=theme.COLOR_TEXT)],
                        spacing=theme.SPACING_SM,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(chips, wrap=True, spacing=theme.SPACING_MD),
                    ft.Row(
                        [
                            ft.FilledButton(
                                "在浏览器中打开预览",
                                icon=ft.Icons.OPEN_IN_BROWSER,
                                on_click=lambda _e: _open_preview(ctx)),
                            ft.OutlinedButton(
                                "打开输出目录", icon=ft.Icons.FOLDER_OPEN,
                                on_click=lambda _e: _open_out_dir(ctx)),
                            ft.OutlinedButton(
                                "返回导出", icon=ft.Icons.ARROW_BACK,
                                on_click=lambda _e: ctx.go(3)),
                        ],
                        wrap=True, spacing=theme.SPACING_SM,
                    ),
                ],
                spacing=theme.SPACING_MD,
            ),
            padding=ft.Padding.only(
                left=theme.SPACING_LG, top=theme.SPACING_LG,
                right=theme.SPACING_LG, bottom=theme.SPACING_LG),
        ),
        margin=ft.Margin.only(top=theme.SPACING_SM),
    )

    hint = ft.Text(
        "预览通过本机临时 HTTP 服务（127.0.0.1）提供，仅本机可访问；"
        "关闭 GUI 后服务自动停止。",
        size=11, color=theme.COLOR_TEXT_MUTED)

    return ft.Container(
        content=ft.Column(
            [header, info, summary, hint],
            spacing=theme.SPACING_SM,
            scroll=ft.ScrollMode.AUTO,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG, top=theme.SPACING_LG,
            right=theme.SPACING_LG, bottom=theme.SPACING_LG),
        expand=True,
    )
