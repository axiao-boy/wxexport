"""Reusable visual helpers that paper over Flet 1.x API churn.

Flet 1.1.4 removed some convenience globals (``ft.border.all``,
``ft.alignment.center``). Centralize the replacements here so pages stay
readable and a future Flet upgrade only touches this file.
"""

from __future__ import annotations

import flet as ft

from .. import theme

# Centered alignment (no pre-made constant exists in 1.1.4).
ALIGN_CENTER = ft.Alignment(0, 0)


def border_all(color: str, width: int = 1) -> ft.Border:
    """A uniform border on all four sides."""
    side = ft.BorderSide(width=width, color=color)
    return ft.Border(left=side, right=side, top=side, bottom=side)


def card(title: str, controls: list[ft.Control]) -> ft.Control:
    """A titled surface card shared by the settings / welcome / AV pages.

    Keeps the visual treatment in one place so a future theme pass (M6-4)
    only touches this helper instead of every page.
    """
    return ft.Card(
        content=ft.Container(
            content=ft.Column(
                [ft.Text(title, size=15, weight=ft.FontWeight.W_600,
                         color=theme.COLOR_TEXT)]
                + controls,
                spacing=theme.SPACING_MD,
            ),
            padding=ft.Padding.only(
                left=theme.SPACING_LG, top=theme.SPACING_MD,
                right=theme.SPACING_LG, bottom=theme.SPACING_MD),
            bgcolor=theme.COLOR_SURFACE,
            border=border_all(theme.COLOR_BORDER),
            border_radius=theme.RADIUS_MD,
        ),
        margin=ft.Margin.only(bottom=theme.SPACING_SM),
        elevation=0,
    )
