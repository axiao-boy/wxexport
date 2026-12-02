"""Windows elevation helpers: detect admin and relaunch elevated via UAC.

Best-effort by design: works cleanly for the packaged ``wxexport-gui.exe``
(``sys.executable`` is the exe); for ``python -m wxexport.gui`` dev runs the
relaunch may need manual intervention, in which case the caller toasts an
explanation. Never raises — callers treat ``False`` as "could not do it".
"""

from __future__ import annotations

import sys


def is_admin() -> bool:
    """True if the current process is running elevated (Windows)."""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def relaunch_as_admin() -> bool:
    """Request a UAC elevation restart of the current process.

    Returns True if the relaunch was requested (the elevated process may still
    fail to start for unrelated reasons); False if it cannot be attempted.
    """
    try:
        import ctypes

        params = " ".join(
            f'"{arg}"' if " " in arg else arg for arg in sys.argv[1:]
        )
        # ShellExecuteW returns a value > 32 on success.
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, params, None, 1
        )
        return rc > 32
    except Exception:  # noqa: BLE001
        return False
