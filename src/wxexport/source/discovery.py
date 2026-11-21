from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ACCOUNT_PATTERN = re.compile(r"^(wxid_[0-9a-z]+|[A-Za-z0-9_\-]{6,})$")


@dataclass
class Account:
    wxid: str
    root: Path
    version: str
    msg_dbs: list[Path] = field(default_factory=list)
    media_dbs: list[Path] = field(default_factory=list)
    contact_db: Path | None = None
    client_version: str | None = None

    @property
    def has_data(self) -> bool:
        return bool(self.msg_dbs)

    def summary(self) -> dict:
        return {
            "wxid": self.wxid,
            "root": str(self.root),
            "version": self.version,
            "client_version": self.client_version,
            "msg_dbs": [p.name for p in self.msg_dbs],
            "media_dbs": [p.name for p in self.media_dbs],
            "contact_db": self.contact_db.name if self.contact_db else None,
            "msg_db_bytes": sum(p.stat().st_size for p in self.msg_dbs),
        }


def _shard_key(path: Path) -> tuple[str, int]:
    m = re.match(r"^([A-Za-z]+)(\d+)\.db$", path.name)
    if not m:
        return path.name, -1
    return m.group(1), int(m.group(2))


def _sorted_dbs(paths: list[Path]) -> list[Path]:
    return sorted(paths, key=lambda p: (_shard_key(p)[0], _shard_key(p)[1]))


def client_version() -> str | None:
    """从注册表读取客户端版本（仅 Windows，失败返回 None）。"""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Tencent\WeChat") as k:
            install, _ = winreg.QueryValueEx(k, "InstallPath")
    except OSError:
        return None
    exe = Path(install) / "WeChat.exe"
    if not exe.exists():
        return None
    try:
        import ctypes
        from ctypes import wintypes

        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(str(exe), None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(str(exe), 0, size, buf):
            return None
        ptr = ctypes.c_void_p()
        length = wintypes.UINT()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return None

        class VSFixed(ctypes.Structure):
            _fields_ = [
                ("dwSignature", ctypes.c_uint32),
                ("dwStrucVersion", ctypes.c_uint32),
                ("dwFileVersionMS", ctypes.c_uint32),
                ("dwFileVersionLS", ctypes.c_uint32),
            ]

        info = ctypes.cast(ptr, ctypes.POINTER(VSFixed)).contents
        return f"{info.dwFileVersionMS >> 16}.{info.dwFileVersionMS & 0xFFFF}." \
               f"{info.dwFileVersionLS >> 16}.{info.dwFileVersionLS & 0xFFFF}"
    except Exception:
        return None


def _detect_account(dir_path: Path, version: str | None) -> Account | None:
    msg_dir = dir_path / "Msg"
    if (dir_path / "db_storage").is_dir():
        db_storage = dir_path / "db_storage"
        msg_dbs = _sorted_dbs(list((db_storage / "message").glob("message_*.db")))
        media_dbs = _sorted_dbs(list((db_storage / "media").glob("media_*.db")))
        contact_db = db_storage / "contact" / "contact.db"
        return Account(
            wxid=dir_path.name,
            root=dir_path,
            version="4.x",
            msg_dbs=msg_dbs,
            media_dbs=media_dbs,
            contact_db=contact_db if contact_db.exists() else None,
        )

    if msg_dir.is_dir():
        msg_dbs = _sorted_dbs(list((msg_dir / "Multi").glob("MSG*.db")))
        media_dbs = _sorted_dbs(list((msg_dir / "Multi").glob("MediaMSG*.db")))
        contact_db = msg_dir / "MicroMsg.db"
        if not msg_dbs and not contact_db.exists():
            return None
        return Account(
            wxid=dir_path.name,
            root=dir_path,
            version="3.x",
            msg_dbs=msg_dbs,
            media_dbs=media_dbs,
            contact_db=contact_db if contact_db.exists() else None,
        )
    return None


def discover(root: Path) -> list[Account]:
    """扫描数据根目录，返回可用账号。"""
    if not root.exists():
        return []
    accounts: list[Account] = []
    version = client_version()
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name in {"All Users", "Applet", "WMPF"}:
            continue
        account = _detect_account(child, version)
        if account and account.has_data:
            account.client_version = version
            accounts.append(account)
    return accounts


def pick_account(accounts: list[Account], name: str | None) -> Account:
    if not accounts:
        raise SystemExit("未发现可用的微信数据目录，请用 --wechat-root 指定")
    if not name:
        if len(accounts) > 1:
            names = ", ".join(a.wxid for a in accounts)
            raise SystemExit(f"发现多个账号，请用 --account 指定：{names}")
        return accounts[0]
    for account in accounts:
        if account.wxid == name:
            return account
    raise SystemExit(f"未找到账号 {name}")
