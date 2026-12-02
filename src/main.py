"""Flet build entry point for the wxexport GUI.

``flet build`` resolves the entry as a *flat file* inside the configured app
path (``[tool.flet.app].path = "src"``) — it does NOT support a dotted package
path like ``wxexport.gui.app`` (it would strip the last segment as a file
extension and look for ``wxexport.gui.py``). This module is the flat launcher:
it imports the real entry by its full package name so the relative imports
inside ``wxexport.gui`` keep working at runtime.

This file is only used by ``flet build``; it is not installed by ``pip`` (only
the ``wxexport`` package is) and does not affect the ``wxexport-gui`` console
script, which points directly at ``wxexport.gui.app:main``.
"""

from wxexport.gui.app import main

if __name__ == "__main__":
    main()
