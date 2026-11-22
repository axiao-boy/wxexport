from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def default_wechat_root() -> Path:
    """微信数据根目录：客户端正在运行时优先对应的版本。"""
    home = Path(os.environ.get("USERPROFILE", Path.home()))
    legacy = home / "Documents" / "WeChat Files"
    modern = home / "xwechat_files"
    try:
        from .key.memory4 import find_pids

        if modern.exists() and find_pids(("Weixin.exe",)):
            return modern
    except Exception:
        pass
    if legacy.exists():
        return legacy
    return modern if modern.exists() else legacy


def default_work_dir() -> Path:
    return Path.cwd() / ".wxexport"


def default_export_dir() -> Path:
    return Path.cwd() / "export"


@dataclass
class Settings:
    wechat_root: Path = field(default_factory=default_wechat_root)
    work_dir: Path = field(default_factory=default_work_dir)
    export_dir: Path = field(default_factory=default_export_dir)
    account: str | None = None
    key_hex: str | None = None
    db_dir: Path | None = None
    emoticon_key_hex: str | None = None
    emoticon_iv_hex: str | None = None
    with_media: bool = True
    only_chat: str | None = None
    since: int | None = None

    def ensure_dirs(self) -> None:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.export_dir.mkdir(parents=True, exist_ok=True)

    @property
    def plain_dir(self) -> Path:
        """解密后的明文库目录（3.x）。"""
        return self.work_dir / "plain"

    @property
    def plain4_dir(self) -> Path:
        """解密后的明文库目录（4.x，与 3.x 严格分开）。"""
        return self.work_dir / "plain4"

    @property
    def key4_path(self) -> Path:
        """旧版 4.x 逐库密钥缓存（兼容读取）。"""
        return self.work_dir / "key4.bin"

    def key4_path_for(self, wxid: str) -> Path:
        """按账号隔离的 4.x 逐库密钥缓存。"""
        safe = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in wxid)
        return self.work_dir / f"key4.{safe}.bin"
