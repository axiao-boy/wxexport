"""Shared GUI session state and cross-page coordination.

The :class:`GuiContext` is created once in :mod:`wxexport.gui.main_page` and
passed to every page builder. It holds the data the wizard accumulates as the
user moves through the steps (discovered accounts, the selected account, the
resolved key) plus thin UI helpers (toast, dialog, navigation) so pages stay
focused on presentation.

All heavy lifting is delegated to :mod:`wxexport.gui.tasks.core`, which wraps
the existing ``wxexport`` core library — the context never calls core logic
directly.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import flet as ft

from ..source.discovery import Account


def default_gui_work_dir() -> Path:
    """Stable per-user working directory for caches and plaintext DBs.

    The CLI defaults to ``cwd/.wxexport`` which is fragile for a GUI launched
    from a shortcut; use a fixed per-user location so key caches and decrypted
    databases persist across launches.
    """
    home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    return home / ".wxexport"


@dataclass
class KeyResult:
    """Outcome of key resolution for the selected account.

    ``mode`` is one of: ``cache3`` / ``memory3`` / ``manual3`` /
    ``cache4`` / ``memory4`` / ``dbdir``. For 3.x the raw key is in
    ``key_hex``; for 4.x the per-database key map is in ``keys4``.
    """

    ok: bool
    mode: str
    message: str
    profile: str = ""
    key_hex: str = ""
    keys4: dict = field(default_factory=dict)
    db_dir: Optional[Path] = None
    logs: list[str] = field(default_factory=list)


@dataclass
class ExportConfig:
    """Export options collected on the config page and consumed by M4.

    Fields map 1:1 to the real core-library / CLI options (see
    ``wxexport.cli.cmd_export``); options the core does not yet support
    (per-media-type toggles, voice-to-WAV) are intentionally absent.
    """

    out_dir: Path
    format: str = "jsonl"          # jsonl | json (bundle)
    with_media: bool = True
    download_stickers: bool = False  # 4.x only
    no_official: bool = False
    full: bool = False              # False = 增量续跑
    since: str = ""                 # "" or YYYY-MM-DD


def default_export_dir(work_dir: Path) -> Path:
    return work_dir / "export"


@dataclass
class GuiContext:
    page: ft.Page
    wechat_root: Path
    work_dir: Path = field(default_factory=default_gui_work_dir)

    accounts: list[Account] = field(default_factory=list)
    selected: Optional[Account] = None
    key: Optional[KeyResult] = None

    detect_busy: bool = False
    detect_error: str = ""
    detect_scanned: bool = False
    key_busy: bool = False

    # Transient inputs held across page rebuilds (account page).
    manual_key: str = ""
    db_dir_text: str = ""

    # M3 export-config state.
    conversations: list = field(default_factory=list)
    selected_ids: set = field(default_factory=set)
    config: Optional[ExportConfig] = None
    search_text: str = ""
    config_busy: bool = False
    config_error: str = ""
    config_logs: list[str] = field(default_factory=list)
    config_loaded: bool = False
    plain_root: Optional[Path] = None
    schema: Any = None

    file_picker: Optional[ft.FilePicker] = None

    _navigate: Optional[Callable[[int], None]] = None
    _rerender: Optional[Callable[[], None]] = None

    # ---- navigation -------------------------------------------------------
    def go(self, index: int) -> None:
        if self._navigate is not None:
            self._navigate(index)

    def rerender(self) -> None:
        if self._rerender is not None:
            self._rerender()

    # ---- lightweight UI helpers ------------------------------------------
    def toast(self, message: str, color: Optional[str] = None) -> None:
        """Show a transient snack-bar. Safe to call from any handler."""
        snack = ft.SnackBar(
            content=ft.Text(message),
            bgcolor=color,
        )
        self.page.snack_bar = snack
        snack.open = True
        self.page.update()

    def show_dialog(self, title: str, body: str) -> None:
        dlg = ft.AlertDialog(
            title=ft.Text(title),
            content=ft.Text(body, selectable=True),
            actions=[
                ft.TextButton("确定", on_click=lambda _e: self._close_dialog(dlg)),
            ],
        )
        self.page.dialog = dlg
        dlg.open = True
        self.page.update()

    def _close_dialog(self, dlg: ft.AlertDialog) -> None:
        dlg.open = False
        self.page.update()
