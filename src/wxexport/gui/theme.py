"""Shared visual tokens for the wxexport GUI (Flet 1.x).

The ``COLOR_*`` names are **Flet Material-3 color-scheme tokens**, not fixed
hex. Flet resolves them at render time against the active theme (light or dark,
configured by :func:`apply_theme`), so every page that references
``theme.COLOR_*`` gets correct light/dark colors automatically — no per-page
rebuild is needed when the user switches theme, and even the navigation rail
repaints live.

The brand palette is defined once in :func:`light_scheme` / :func:`dark_scheme`
so built-in Flet widgets (buttons, inputs, ...) and our custom surfaces share
one source of truth.
"""

from __future__ import annotations

import flet as ft
from wxexport import __version__

# Adaptive tokens (resolve against the active ColorScheme).
COLOR_BG = ft.Colors.SURFACE_CONTAINER_LOW
COLOR_SURFACE = ft.Colors.SURFACE
COLOR_PRIMARY = ft.Colors.PRIMARY
COLOR_PRIMARY_FG = ft.Colors.ON_PRIMARY
COLOR_TEXT = ft.Colors.ON_SURFACE
COLOR_TEXT_MUTED = ft.Colors.ON_SURFACE_VARIANT
COLOR_BORDER = ft.Colors.OUTLINE_VARIANT

# Semantic colors stay fixed hex: green / amber / red read well on both the
# light and dark surfaces.
COLOR_SUCCESS = "#16a34a"
COLOR_WARNING = "#f59e0b"
COLOR_ERROR = "#dc2626"

SPACING_XS = 4
SPACING_SM = 8
SPACING_MD = 16
SPACING_LG = 24
SPACING_XL = 40

RADIUS_SM = 8
RADIUS_MD = 12
RADIUS_LG = 16

APP_TITLE = "wxexport · 微信聊天记录导出"
APP_VERSION = __version__

_THEME_MODE = {
    "light": ft.ThemeMode.LIGHT,
    "dark": ft.ThemeMode.DARK,
    "system": ft.ThemeMode.SYSTEM,
}


def light_scheme() -> ft.ColorScheme:
    """Brand-tuned light ColorScheme (wxexport blue on white)."""
    return ft.ColorScheme(
        primary="#2563eb", on_primary="#ffffff",
        primary_container="#dbeafe", on_primary_container="#1e3a8a",
        secondary="#0ea5e9", on_secondary="#ffffff",
        surface="#ffffff", on_surface="#1f2937",
        on_surface_variant="#6b7280",
        outline="#e5e7eb", outline_variant="#e5e7eb",
        error="#dc2626", on_error="#ffffff",
        inverse_surface="#1f2937",
    )


def dark_scheme() -> ft.ColorScheme:
    """Brand-tuned dark ColorScheme (lighter blue on slate)."""
    return ft.ColorScheme(
        primary="#60a5fa", on_primary="#0b1220",
        primary_container="#1e3a8a", on_primary_container="#dbeafe",
        secondary="#38bdf8", on_secondary="#082f49",
        surface="#111827", on_surface="#f3f4f6",
        on_surface_variant="#9ca3af",
        outline="#374151", outline_variant="#374151",
        error="#f87171", on_error="#450a0a",
        inverse_surface="#f3f4f6",
    )


def apply_theme(page: ft.Page, mode: str) -> None:
    """Install both themes and activate ``mode``.

    Idempotent: safe to call at startup and whenever the user changes the
    theme in Settings. ``page.update`` failures before the first paint are
    swallowed (the initial add() will still paint with these values).
    """
    page.theme = ft.Theme(color_scheme=light_scheme())
    page.dark_theme = ft.Theme(color_scheme=dark_scheme())
    page.theme_mode = _THEME_MODE.get(mode, ft.ThemeMode.LIGHT)
    page.bgcolor = COLOR_BG
    try:
        page.update()
    except Exception:  # noqa: BLE001 — may be called before first paint
        pass
