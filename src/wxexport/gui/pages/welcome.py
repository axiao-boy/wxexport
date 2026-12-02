"""First-run welcome / onboarding page.

Shown once at startup when ``settings["first_run_done"]`` is False. It explains
where the data comes from, states the read-only / no-network security promise,
flags the AV false-positive risk, and lets the user confirm the working
directory. The "开始使用" CTA is gated behind an acknowledgment checkbox so the
security declaration is informed consent, not just wall text.

The page is rendered via ``ctx.show_page("welcome")`` (not a rail entry) since
it is a one-time flow; it can be re-opened from Settings.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft

from .. import settings_store
from .. import theme
from ..context import GuiContext
from ..legal import AV_GUIDE_TEXT, SECURITY_BULLETS
from ..widgets.common import card


async def _browse_work_dir(ctx: GuiContext, field: ft.TextField) -> None:
    if ctx.file_picker is None:
        ctx.toast("文件选择器不可用", theme.COLOR_ERROR)
        return
    initial = field.value or str(ctx.work_dir)
    path = await asyncio.to_thread(
        ctx.file_picker.get_directory_path,
        dialog_title="选择工作目录",
        initial_directory=initial,
    )
    if not path:
        return
    new_dir = Path(path)
    # No export task has started yet at first launch, so relocating the work
    # directory (and reloading settings from it) is safe — derived paths are
    # read lazily by the task layer.
    ctx.work_dir = new_dir
    ctx.settings = settings_store.load(new_dir)
    ctx.save_settings()
    field.value = str(new_dir)
    try:
        field.update()
    except RuntimeError:
        pass
    ctx.toast(f"工作目录已设为 {new_dir}", theme.COLOR_SUCCESS)


def _bullet(title: str, body: str) -> ft.Control:
    return ft.Row(
        [
            ft.Text("✓", color=theme.COLOR_SUCCESS,
                    weight=ft.FontWeight.BOLD, size=14),
            ft.Column(
                [
                    ft.Text(title, weight=ft.FontWeight.W_600,
                            color=theme.COLOR_TEXT),
                    ft.Text(body, color=theme.COLOR_TEXT_MUTED, size=12),
                ],
                spacing=2, tight=True,
            ),
        ],
        spacing=theme.SPACING_SM,
        vertical_alignment=ft.CrossAxisAlignment.START,
    )


def build(ctx: GuiContext) -> ft.Control:
    ack = ft.Checkbox(
        label="我已阅读并同意：本工具只读、不联网、不修改原始数据",
        value=False,
    )
    cta = ft.FilledButton(
        "开始使用", icon=ft.Icons.PLAY_ARROW, disabled=True,
    )

    def _on_ack(e) -> None:
        cta.disabled = not bool(e.control.value)
        try:
            cta.update()
        except RuntimeError:
            pass

    def _on_start(_e) -> None:
        if not ack.value:
            return
        ctx.settings["first_run_done"] = True
        ctx.save_settings()
        ctx.go(0)

    ack.on_change = _on_ack
    cta.on_click = _on_start

    work_field = ft.TextField(
        value=str(ctx.work_dir),
        label="工作目录（存放密钥缓存与临时解密库）",
        read_only=True,
    )

    source_card = card(
        "数据来源",
        [
            ft.Text(
                "wxexport 读取本机已登录的 PC 微信（3.x / 4.x）的本地数据目录，"
                "解密数据库后导出为 JSON / JSONL。导出前请保持微信登录并运行。",
                color=theme.COLOR_TEXT_MUTED,
            ),
        ],
    )

    security_card = card(
        "安全声明",
        [_bullet(t, b) for t, b in SECURITY_BULLETS],
    )

    av_card = card(
        "关于杀毒软件误报",
        [
            ft.Text(
                "读取内存 + 批量解密的行为可能被 360 / Defender 启发式拦截，"
                "属于误报。建议先阅读详细说明，必要时把程序加入信任区。",
                color=theme.COLOR_TEXT_MUTED,
            ),
            ft.Row(
                [
                    ft.OutlinedButton(
                        "查看详细说明", icon=ft.Icons.INFO_OUTLINE,
                        on_click=lambda _e: ctx.show_dialog(
                            "关于杀毒软件误报", AV_GUIDE_TEXT)),
                    ft.OutlinedButton(
                        "查看完整引导页", icon=ft.Icons.MENU_BOOK,
                        on_click=lambda _e: ctx.show_page("av_guide")),
                ],
                spacing=theme.SPACING_SM, wrap=True,
            ),
        ],
    )

    workdir_card = card(
        "工作目录",
        [
            ft.Text(
                "密钥缓存与解密后的临时明文库存放于此（可能占用较大空间），"
                "可在下方更改位置。",
                color=theme.COLOR_TEXT_MUTED,
            ),
            ft.Row(
                [work_field,
                 ft.OutlinedButton(
                     "更改…", icon=ft.Icons.FOLDER_OPEN,
                     on_click=lambda _e: ctx.page.run_task(
                         _browse_work_dir(ctx, work_field)))],
                spacing=theme.SPACING_SM,
            ),
        ],
    )

    return ft.Container(
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Icon(ft.Icons.SHIELD, color=theme.COLOR_PRIMARY,
                                size=28),
                        ft.Column(
                            [
                                ft.Text("欢迎使用 wxexport", size=24,
                                        weight=ft.FontWeight.BOLD,
                                        color=theme.COLOR_TEXT),
                                ft.Text(
                                    "导出微信聊天记录为 JSON / JSONL · 全程本地、只读",
                                    color=theme.COLOR_TEXT_MUTED),
                            ],
                            spacing=2, tight=True,
                        ),
                    ],
                    spacing=theme.SPACING_MD,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Container(height=theme.SPACING_MD),
                source_card,
                security_card,
                av_card,
                workdir_card,
                ft.Divider(),
                ack,
                ft.Row([cta], alignment=ft.MainAxisAlignment.END),
            ],
            spacing=theme.SPACING_SM,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_XL, top=theme.SPACING_LG,
            right=theme.SPACING_XL, bottom=theme.SPACING_LG),
        expand=True,
    )
