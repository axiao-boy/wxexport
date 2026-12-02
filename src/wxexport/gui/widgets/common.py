"""Reusable visual helpers that paper over Flet 1.x API churn.

Flet 1.1.4 removed some convenience globals (``ft.border.all``,
``ft.alignment.center``). Centralize the replacements here so pages stay
readable and a future Flet upgrade only touches this file.
"""

from __future__ import annotations

import flet as ft

# Centered alignment (no pre-made constant exists in 1.1.4).
ALIGN_CENTER = ft.Alignment(0, 0)


def border_all(color: str, width: int = 1) -> ft.Border:
    """A uniform border on all four sides."""
    side = ft.BorderSide(width=width, color=color)
    return ft.Border(left=side, right=side, top=side, bottom=side)
