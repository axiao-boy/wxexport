"""Regression guards for the M6-4 theme system (adaptive tokens + schemes).

The GUI can't be rendered headlessly, so these tests assert the theme wiring:
both schemes construct, ``apply_theme`` installs them and flips
``theme_mode``, and the adaptive color constants are real Flet tokens (not
``None``), which is what makes dark mode actually work across all pages.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import flet as ft  # noqa: E402

from wxexport.gui import theme  # noqa: E402


class FakePage:
    def __init__(self):
        self.theme = None
        self.dark_theme = None
        self.theme_mode = None
        self.bgcolor = None

    def update(self, *args, **kwargs):
        pass


class ThemeTest(unittest.TestCase):
    def test_schemes_construct_and_brand_differs_by_mode(self):
        light = theme.light_scheme()
        dark = theme.dark_scheme()
        self.assertIsInstance(light, ft.ColorScheme)
        self.assertIsInstance(dark, ft.ColorScheme)
        # Brand primary adapts (blue in light, lighter blue in dark).
        self.assertNotEqual(light.primary, dark.primary)

    def test_apply_theme_installs_both_and_sets_mode(self):
        page = FakePage()
        theme.apply_theme(page, "dark")
        self.assertIsInstance(page.theme, ft.Theme)
        self.assertIsInstance(page.dark_theme, ft.Theme)
        self.assertEqual(page.theme_mode, ft.ThemeMode.DARK)
        self.assertIsNotNone(page.bgcolor)

        theme.apply_theme(page, "light")
        self.assertEqual(page.theme_mode, ft.ThemeMode.LIGHT)

        theme.apply_theme(page, "system")
        self.assertEqual(page.theme_mode, ft.ThemeMode.SYSTEM)

        # Unknown mode falls back to light.
        theme.apply_theme(page, "nonsense")
        self.assertEqual(page.theme_mode, ft.ThemeMode.LIGHT)

    def test_adaptive_colors_are_real_tokens(self):
        for name in ("COLOR_BG", "COLOR_SURFACE", "COLOR_TEXT",
                     "COLOR_TEXT_MUTED", "COLOR_BORDER", "COLOR_PRIMARY",
                     "COLOR_PRIMARY_FG"):
            value = getattr(theme, name)
            self.assertIsNotNone(value, name)


if __name__ == "__main__":
    unittest.main()
