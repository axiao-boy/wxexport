"""Persisted GUI settings: theme + export defaults + first-run flag.

Stored as a single JSON file (``<work_dir>/gui_settings.json``) so preferences
survive restarts. The store is intentionally a plain dict with safe defaults;
missing keys always fall back to the defaults below.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULTS: dict[str, Any] = {
    # Appearance: "light" | "dark" | "system"
    "theme": "light",
    # Defaults applied when the export-config page builds a fresh config.
    "default_out_dir": "",          # "" => work_dir / "export"
    "default_format": "jsonl",      # "jsonl" | "json"
    "default_with_media": True,
    "default_no_official": False,
    "default_full": False,
    "default_download_stickers": False,
    "cache_key": True,              # cache resolved 3.x key with DPAPI
    "log_level": "INFO",            # reserved
    "first_run_done": False,        # first-run wizard shown?
}


def settings_path(work_dir: Path) -> Path:
    return work_dir / "gui_settings.json"


def load(work_dir: Path) -> dict[str, Any]:
    """Return settings merged over defaults; never raises on a bad file."""
    data = dict(DEFAULTS)
    path = settings_path(work_dir)
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        except Exception:  # noqa: BLE001 — corrupt file: fall back to defaults
            pass
    return data


def save(work_dir: Path, settings: dict[str, Any]) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    settings_path(work_dir).write_text(
        json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8"
    )
