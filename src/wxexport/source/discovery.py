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
    # 仅 4.x：公众号消息库、会话库、库内真实账号名（目录名可能带 _ab20 后缀）
    biz_msg_dbs: list[Path] = field(default_factory=list)
    session_db: Path | None = None
    self_username: str | None = None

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
            "biz_msg_dbs": [p.name for p in self.biz_msg_dbs],
            "session_db": self.session_db.name if self.session_db else None,
            "msg_db_bytes": sum(p.stat().st_size for p in self.msg_dbs),
        }


def _shard_key(path: Path) -> tuple[str, int]:
    m = re.match(r"^([A-Za-z]+)(\d+)\.db$", path.name)
    if not m:
        return path.name, -1
    return m.group(1), int(m.group(2))


def _sorted_dbs(paths: list[Path]) -> list[Path]:
    return sorted(paths, key=lambda p: (_shard_key(p)[0], _shard_key(p)[1]))


def _file_version(exe: Path) -> str | None:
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


def _install_path(subkey: str) -> Path | None:
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            rf"Software\Tencent\{subkey}") as k:
            install, _ = winreg.QueryValueEx(k, "InstallPath")
    except OSError:
        return None
    return Path(install)


def client_version() -> str | None:
    """从注册表读取 3.x 客户端版本（失败返回 None）。"""
    install = _install_path("WeChat")
    return _file_version(install / "WeChat.exe") if install else None


def client_version4() -> str | None:
    """从注册表读取 4.x 客户端版本（失败返回 None）。"""
    install = _install_path("Weixin")
    return _file_version(install / "Weixin.exe") if install else None


def _detect_account(dir_path: Path) -> Account | None:
    msg_dir = dir_path / "Msg"
    if (dir_path / "db_storage").is_dir():
        db_storage = dir_path / "db_storage"
        message_dir = db_storage / "message"
        msg_dbs = _sorted_dbs([
            p for p in message_dir.glob("message_*.db")
            if re.fullmatch(r"message_\d+\.db", p.name)
        ])
        biz_msg_dbs = _sorted_dbs([
            p for p in message_dir.glob("biz_message_*.db")
            if re.fullmatch(r"biz_message_\d+\.db", p.name)
        ])
        media_dbs = _sorted_dbs(list((db_storage / "media").glob("media_*.db")))
        contact_db = db_storage / "contact" / "contact.db"
        session_db = db_storage / "session" / "session.db"
        return Account(
            wxid=dir_path.name,
            root=dir_path,
            version="4.x",
            msg_dbs=msg_dbs,
            media_dbs=media_dbs,
            contact_db=contact_db if contact_db.exists() else None,
            biz_msg_dbs=biz_msg_dbs,
            session_db=session_db if session_db.exists() else None,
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
    version3 = client_version()
    version4 = client_version4()
    for child in sorted(root.iterdir()):
        if not child.is_dir() or child.name in {"All Users", "Applet", "WMPF"}:
            continue
        account = _detect_account(child)
        if account and account.has_data:
            account.client_version = (version4 if account.version == "4.x"
                                      else version3)
            accounts.append(account)
    return accounts


def _account_label(account: Account) -> str:
    size = sum(p.stat().st_size for p in account.msg_dbs)
    label = (f"{account.wxid}  [{account.version}]  "
             f"{len(account.msg_dbs)} 个消息库，{size / 1048576:.1f} MB")
    if account.client_version:
        label += f"，微信 {account.client_version}"
    return label


def choose_account(accounts: list[Account],
                   marks: set[str] | None = None) -> Account:
    """在终端里按序号选择账号。"""
    marks = marks or set()
    print("发现多个微信账号：")
    for index, account in enumerate(accounts, 1):
        label = _account_label(account)
        if account.wxid in marks:
            label += "  [当前登录]"
        print(f"  {index}. {label}")
    while True:
        try:
            raw = input(
                f"请选择账号序号 (1-{len(accounts)}，直接回车退出)："
            ).strip()
        except EOFError:
            raise SystemExit("\n已取消")
        if not raw:
            raise SystemExit("已取消")
        if raw.isdigit() and 1 <= int(raw) <= len(accounts):
            account = accounts[int(raw) - 1]
            print(f"已选择：{account.wxid}")
            if account.version == "4.x":
                print("提示：4.x 需要该账号保持登录在微信中，才能从内存读取密钥。")
            return account
        print("输入无效，请重新输入。")


def pick_account(accounts: list[Account], name: str | None,
                 prompt: bool = False) -> Account:
    if not accounts:
        raise SystemExit("未发现可用的微信数据目录，请用 --wechat-root 指定")
    if not name:
        if len(accounts) > 1:
            if prompt and sys.stdin.isatty():
                return choose_account(accounts)
            names = ", ".join(a.wxid for a in accounts)
            raise SystemExit(f"发现多个账号，请用 --account 指定：{names}")
        return accounts[0]
    for account in accounts:
        if account.wxid == name:
            return account
    raise SystemExit(f"未找到账号 {name}")
