"""静态预览与本地 HTTP 服务。"""

from __future__ import annotations

import shutil
import threading
import webbrowser
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

TEMPLATE = Path(__file__).with_name("index.html")


def write_preview(export_root: Path) -> Path:
    target = export_root / "index.html"
    shutil.copyfile(TEMPLATE, target)
    return target


def serve(export_root: Path, port: int = 8765, open_browser: bool = True) -> None:
    handler = partial(SimpleHTTPRequestHandler, directory=str(export_root))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{port}/index.html"
    print(f"预览地址：{url}")
    print("Ctrl+C 停止")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
