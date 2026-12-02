"""Main page: left navigation rail + swappable content area.

The ``main`` coroutine is passed to ``ft.run``. It builds the single-window
layout and wires navigation; each step's content comes from
``wxexport.gui.pages.build_page``.
"""

import flet as ft

from . import theme
from . import pages


def _rail_destinations():
    return [
        ft.NavigationRailDestination(icon=ft.Icons.SEARCH, label="检测"),
        ft.NavigationRailDestination(icon=ft.Icons.PERSON, label="账号密钥"),
        ft.NavigationRailDestination(icon=ft.Icons.SETTINGS, label="导出配置"),
        ft.NavigationRailDestination(icon=ft.Icons.PLAY_ARROW, label="执行导出"),
        ft.NavigationRailDestination(icon=ft.Icons.PREVIEW, label="预览"),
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

    step_keys = pages.step_keys()
    content = ft.Container(expand=True, padding=0, bgcolor=theme.COLOR_BG)

    def show(index: int) -> None:
        content.content = pages.build_page(step_keys[index])
        content.update()

    rail = ft.NavigationRail(
        selected_index=0,
        label_type=ft.NavigationRailLabelType.ALL,
        min_width=72,
        min_extended_width=180,
        bgcolor=theme.COLOR_SURFACE,
        destinations=_rail_destinations(),
        on_change=lambda e: show(rail.selected_index),
    )

    content.content = pages.build_page(step_keys[0])

    page.add(
        ft.Row(
            [
                rail,
                ft.VerticalDivider(width=1),
                content,
            ],
            expand=True,
            spacing=0,
        )
    )
