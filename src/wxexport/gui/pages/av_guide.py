"""Dedicated AV false-positive guidance page (M6-3).

Richer than the settings dialog: it lays out the tool's actual behavior,
concrete verification steps users can run to self-certify, and whitelist
guidance — all aligned with README §"关于杀毒软件误报". Reachable from the
welcome page and the settings page via ``ctx.show_page("av_guide")``; not a
rail entry because it is reference material, not a wizard step.
"""

from __future__ import annotations

import flet as ft

from .. import theme
from ..context import GuiContext
from ..legal import AV_BEHAVIOR, AV_VERIFY_STEPS, AV_WHITELIST_NOTE
from ..widgets.common import card


def _item(prefix: str, text: str) -> ft.Control:
    return ft.Row(
        [
            ft.Text(prefix, color=theme.COLOR_PRIMARY,
                    weight=ft.FontWeight.BOLD),
            ft.Text(text, color=theme.COLOR_TEXT_MUTED, expand=True),
        ],
        spacing=theme.SPACING_SM,
        vertical_alignment=ft.CrossAxisAlignment.START,
    )


def build(ctx: GuiContext) -> ft.Control:
    behavior_card = card(
        "工具实际行为",
        [_item("•", b) for b in AV_BEHAVIOR],
    )
    verify_card = card(
        "如何自证清白（验证方法）",
        [_item(f"{i + 1}.", s) for i, s in enumerate(AV_VERIFY_STEPS)],
    )
    handle_card = card(
        "如何处理误报",
        [ft.Text(AV_WHITELIST_NOTE, color=theme.COLOR_TEXT_MUTED)],
    )

    footer = ft.Row(
        [ft.OutlinedButton("返回", icon=ft.Icons.ARROW_BACK,
                           on_click=lambda _e: ctx.rerender())],
        alignment=ft.MainAxisAlignment.START,
    )

    return ft.Container(
        content=ft.Column(
            [
                ft.Text("关于杀毒软件误报", size=24,
                        weight=ft.FontWeight.BOLD, color=theme.COLOR_TEXT),
                ft.Text(
                    "读取内存 + 批量解密的行为与窃密木马特征相似，可能被 "
                    "360 / Defender 启发式拦截——这是误报，不是病毒。"
                    "本页说明工具的实际行为与验证方法。",
                    color=theme.COLOR_TEXT_MUTED),
                ft.Container(height=theme.SPACING_SM),
                behavior_card,
                verify_card,
                handle_card,
                footer,
            ],
            spacing=theme.SPACING_SM,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        ),
        padding=ft.Padding.only(
            left=theme.SPACING_LG, top=theme.SPACING_LG,
            right=theme.SPACING_LG, bottom=theme.SPACING_LG),
        expand=True,
    )
