"""GUI application entry point.

Registered as the ``wxexport-gui`` console/gui script in ``pyproject.toml``.
"""

import flet as ft

from . import theme
from .main_page import main as build_main


def main() -> None:
    """Launch the wxexport desktop GUI."""
    ft.run(
        build_main,
        name=theme.APP_TITLE,
        view=ft.AppView.FLET_APP,
    )
