"""Regression guards for the M6-2 first-run welcome wizard.

* builds the real welcome control tree headlessly (catches Flet 1.x API churn
  such as a renamed icon / removed constructor param);
* verifies the ``first_run_done`` persistence flag the wizard relies on.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import flet as ft  # noqa: E402

from wxexport.gui import pages  # noqa: E402
from wxexport.gui import settings_store  # noqa: E402
from wxexport.gui.context import GuiContext  # noqa: E402


class FakePage:
    def update(self, *args, **kwargs):
        pass

    def run_task(self, coro):
        coro.close()
        return SimpleNamespace()


class WelcomeTest(unittest.TestCase):
    def test_welcome_page_builds_headless(self):
        ctx = GuiContext(
            page=FakePage(), wechat_root=Path("C:/x"),
            work_dir=Path(tempfile.mkdtemp()),
        )
        ctx.file_picker = ft.FilePicker()
        ctrl = pages.build_page("welcome", ctx)
        self.assertIsInstance(ctrl, ft.Control)

    def test_first_run_flag_defaults_false_and_persists(self):
        work = Path(tempfile.mkdtemp())
        self.assertFalse(settings_store.load(work)["first_run_done"])

        # Simulate the wizard's completion: set flag + save.
        s = settings_store.load(work)
        s["first_run_done"] = True
        settings_store.save(work, s)

        self.assertTrue(settings_store.load(work)["first_run_done"])


if __name__ == "__main__":
    unittest.main()
