"""Shared visual tokens for the wxexport GUI (Flet 1.x)."""

from wxexport import __version__

# Hex colors (used directly; avoids ft.colors top-level instability across versions)
COLOR_BG = "#f7f8fa"
COLOR_SURFACE = "#ffffff"
COLOR_PRIMARY = "#2563eb"
COLOR_PRIMARY_FG = "#ffffff"
COLOR_TEXT = "#1f2937"
COLOR_TEXT_MUTED = "#6b7280"
COLOR_BORDER = "#e5e7eb"
COLOR_SUCCESS = "#16a34a"
COLOR_WARNING = "#d97706"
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
