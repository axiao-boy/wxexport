"""Main page: left navigation rail + swappable content area.

The ``main`` coroutine is passed to ``ft.run``. It builds the single-window
layout, wires navigation, creates the shared :class:`GuiContext`, and swaps
the content area for whichever step is selected via
``wxexport.gui.pages.build_page``.
"""

from __future__ import annotations

import flet as ft

from ..config import default_wechat_root
from . import pages
from . import theme
from .context import GuiContext, default_gui_work_dir
from .pages.settings import apply_theme


def _rail_destinations() -> list[ft.NavigationRailDestination]:
    return [
        ft.NavigationRailDestination(icon=ft.Icons.SEARCH, label="检测"),
        ft.NavigationRailDestination(icon=ft.Icons.KEY, label="账号密钥"),
        ft.NavigationRailDestination(icon=ft.Icons.TUNE, label="导出配置"),
        ft.NavigationRailDestination(icon=ft.Icons.PLAY_ARROW, label="执行导出"),
        ft.NavigationRailDestination(icon=ft.Icons.PREVIEW, label="预览"),
        ft.NavigationRailDestination(icon=ft.Icons.SETTINGS, label="设置"),
    ]


async def main(page: ft.Page) -> None:
    page.title = theme.APP_TITLE
    page.theme_mode = ft.ThemeMode.LIGHT
    page.padding = 0
    page.spacing = 0
    page.bgcolor = theme.COLOR_BG
    page.window.width = 1100
    page.window.height = 720
    page.window.min_width = 900
    page.window.min_height = 600

    ctx = GuiContext(
        page=page,
        wechat_root=default_wechat_root(),
        work_dir=default_gui_work_dir(),
    )
    # Shared directory/file picker usable by every page.
    ctx.file_picker = ft.FilePicker()
    page.overlay.append(ctx.file_picker)

    # Apply persisted theme preference before the first paint.
    apply_theme(ctx)

    wizard_keys = pages.step_keys()
    content = ft.Container(expand=True, padding=0, bgcolor=theme.COLOR_BG)
    rail = ft.NavigationRail(
        selected_index=0,
        label_type=ft.NavigationRailLabelType.ALL,
        min_width=72,
        min_extended_width=180,
        bgcolor=theme.COLOR_SURFACE,
        destinations=_rail_destinations(),
    )

    def _render(key: str) -> None:
        content.content = pages.build_page(key, ctx)
        content.update()

    def show(index: int) -> None:
        if 0 <= index < len(wizard_keys):
            ctx._last_wizard_index = index
            key = wizard_keys[index]
        elif index == len(wizard_keys):
            key = "settings"
        else:
            return
        rail.selected_index = index
        rail.update()
        _render(key)

    ctx._navigate = show
    ctx._rerender = lambda: show(rail.selected_index)
    ctx._show_page = _render
    rail.on_change = lambda _e: show(rail.selected_index)

    # First-run onboarding: show the welcome page until the user completes it;
    # afterwards the normal wizard starts at the detect step.
    if ctx.settings.get("first_run_done"):
        show(0)
    else:
        _render("welcome")

    page.add(
        ft.Row(
            [rail, ft.VerticalDivider(width=1), content],
            expand=True,
            spacing=0,
        )
    )
