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
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import flet as ft

from ..source.discovery import Account
from . import settings_store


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
class RunState:
    """Mutable, thread-safe-ish progress state for the M4 run page.

    The export runs in a worker thread (via ``asyncio.to_thread``) whose
    progress / message callbacks only mutate fields on this object; the run
    page polls it from the event-loop thread at ~10 Hz and pushes values to
    controls. Simple attribute writes are atomic under the GIL, so no lock is
    needed for the scalar counters; ``logs`` append is likewise safe.
    """

    running: bool = False
    done: bool = False
    cancelled: bool = False
    error: str = ""
    stage: str = ""
    conv_index: int = 0
    conv_total: int = 0
    current_conv: str = ""
    msg_done: int = 0
    msg_expected: int = 0
    logs: list[str] = field(default_factory=list)
    manifest: Optional[dict] = None
    start_ts: float = 0.0
    end_ts: float = 0.0
    cancel_event: threading.Event = field(default_factory=threading.Event)

    def reset(self) -> None:
        """Fresh state for a new export run (new cancel event)."""
        self.running = False
        self.done = False
        self.cancelled = False
        self.error = ""
        self.stage = ""
        self.conv_index = 0
        self.conv_total = 0
        self.current_conv = ""
        self.msg_done = 0
        self.msg_expected = 0
        self.logs = []
        self.manifest = None
        self.start_ts = 0.0
        self.end_ts = 0.0
        self.cancel_event = threading.Event()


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

    # M4 run-page state (see RunState). ``run_controls`` holds the currently
    # mounted progress controls so the singleton poll loop can keep painting
    # even after the user navigates away and back to this page.
    run_state: RunState = field(default_factory=RunState)
    run_controls: dict = field(default_factory=dict)
    _run_poll_active: bool = False

    # M5 preview: cache the running local preview server so repeated clicks
    # reopen the same URL instead of spawning a new HTTP server each time.
    preview_url: str = ""
    preview_dir: Optional[Path] = None

    # M6 persisted settings (theme + export defaults); loaded from work_dir.
    settings: dict = field(default_factory=dict)
    _last_wizard_index: int = 0

    file_picker: Optional[ft.FilePicker] = None

    _navigate: Optional[Callable[[int], None]] = None
    _rerender: Optional[Callable[[], None]] = None
    _show_page: Optional[Callable[[str], None]] = None

    def __post_init__(self) -> None:
        if not self.settings:
            self.settings = settings_store.load(self.work_dir)

    # ---- navigation -------------------------------------------------------
    def go(self, index: int) -> None:
        if self._navigate is not None:
            self._navigate(index)

    def rerender(self) -> None:
        if self._rerender is not None:
            self._rerender()

    def show_page(self, key: str) -> None:
        """Render a page by key directly (for non-rail pages, e.g. welcome).

        Unlike :meth:`go`, this does not touch the navigation rail's selected
        index, so one-time / auxiliary pages can be shown without adding a rail
        entry.
        """
        if self._show_page is not None:
            self._show_page(key)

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

    # ---- M4 run coordination ---------------------------------------------
    def reset_run_state(self) -> None:
        """Clear run progress so a fresh export can start."""
        self.run_state.reset()
        self._run_poll_active = False
        self.run_controls = {}

    # ---- M6 settings ------------------------------------------------------
    def save_settings(self) -> None:
        """Persist ``self.settings`` to ``<work_dir>/gui_settings.json``."""
        settings_store.save(self.work_dir, self.settings)

    def default_export_config(self) -> "ExportConfig":
        """Build a fresh ExportConfig from persisted defaults."""
        s = self.settings
        out_dir = (
            Path(s["default_out_dir"])
            if s.get("default_out_dir")
            else default_export_dir(self.work_dir)
        )
        return ExportConfig(
            out_dir=out_dir,
            format=s.get("default_format", "jsonl"),
            with_media=bool(s.get("default_with_media", True)),
            no_official=bool(s.get("default_no_official", False)),
            full=bool(s.get("default_full", False)),
            download_stickers=bool(s.get("default_download_stickers", False)),
        )
