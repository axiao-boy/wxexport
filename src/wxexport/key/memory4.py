"""微信 4.x 密钥采集。

4.x 每个数据库使用独立密钥：内存中的 codec ctx 保存着被 MMV1$ 固定掩码
异或过的 AES/HMAC key。本模块只读扫描微信进程内存，按 ctx 结构特征定位，
还原 key 后用各库首页校验并建立“库 -> key”映射，无需注入或 hook。
"""

from __future__ import annotations

import ctypes
import json
import struct
from ctypes import wintypes
from pathlib import Path

from ..crypto.sqlcipher4 import (
    PAGE_SIZE,
    db_mac_ok,
    db_page1_ok,
)

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
MEM_PRIVATE = 0x20000
MEM_MAPPED = 0x40000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
READABLE = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}
TH32CS_SNAPPROCESS = 0x00000002
MAX_PATH = 260

# MMV1$ 混淆只是一个固定 XOR 掩码
MASK = bytes.fromhex(
    "55e80c9fcc23e3482f4654d4f9d7237e1acc83e5cad1413c7fc659cb2a43adaf"
)
# codec ctx 布局特征：iter/cipher/keyLen/ivLen/pageSize/reserve/hmacSize
CTX_FIELDS = {0x04: 256000, 0x08: 2, 0x10: 32, 0x14: 16,
              0x1C: 4096, 0x24: 80, 0x28: 64}
CTX_NEED = max(CTX_FIELDS) + 4
ITER_PATTERN = struct.pack("<I", 256000)


# 已验证的内存 ctx 结构对应版本；其它版本仍会尝试扫描，但失败时给出明确提示
VERIFIED_VERSIONS = {"4.2.0.53"}


def version_note(version: str | None) -> str:
    if version and version not in VERIFIED_VERSIONS:
        return (f"当前微信版本 {version} 尚未验证（已验证 4.2.0.53）；"
                "若密钥扫描失败，可能是内存结构随升级发生变化。")
    return ""


def _log_version(log) -> str | None:
    from ..source.discovery import client_version4

    version = client_version4()
    if version:
        log(f"微信 4.x 客户端版本：{version}")
    return version


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * MAX_PATH),
    ]


class MEMORY_BASIC_INFORMATION64(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_ulonglong),
        ("AllocationBase", ctypes.c_ulonglong),
        ("AllocationProtect", wintypes.DWORD),
        ("__alignment1", wintypes.DWORD),
        ("RegionSize", ctypes.c_ulonglong),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("__alignment2", wintypes.DWORD),
    ]


k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                               ctypes.c_size_t]
k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.OpenProcess.restype = wintypes.HANDLE


def find_pids(names: tuple[str, ...] = ("Weixin.exe", "WeChat.exe")) -> list[int]:
    snapshot = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == -1:
        return []
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    lowered = {name.lower() for name in names}
    pids: list[int] = []
    try:
        ok = k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() in lowered:
                pids.append(entry.th32ProcessID)
            ok = k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snapshot)
    return pids


def _read(handle, address: int, size: int) -> bytes | None:
    buf = ctypes.create_string_buffer(size)
    read = ctypes.c_size_t()
    ok = k32.ReadProcessMemory(handle, ctypes.c_void_p(address), buf, size,
                               ctypes.byref(read))
    if not ok or read.value != size:
        return None
    return buf.raw[:size]


def _regions(handle):
    """只遍历堆（私有/映射）区域，跳过模块映像。"""
    mbi = MEMORY_BASIC_INFORMATION64()
    address = 0
    while address < 0x7FFFFFFFFFFF:
        got = k32.VirtualQueryEx(handle, ctypes.c_void_p(address), ctypes.byref(mbi),
                                 ctypes.sizeof(mbi))
        if not got:
            break
        base, size = mbi.BaseAddress, mbi.RegionSize
        protect = mbi.Protect
        if (mbi.State == MEM_COMMIT and size > 0
                and mbi.Type in (MEM_PRIVATE, MEM_MAPPED)
                and (protect & 0xFF) in READABLE
                and not (protect & PAGE_GUARD)
                and protect != PAGE_NOACCESS):
            yield base, size
        address = base + size
        if address <= base:
            break


def _xor(data: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(data, MASK))


def _looks_like_ctx(data: bytes, offset: int) -> bool:
    for rel, want in CTX_FIELDS.items():
        if int.from_bytes(data[offset + rel:offset + rel + 4], "little") != want:
            return False
    return True


def _ctx_keys(handle, ctx_address: int) -> tuple[bytes, bytes] | None:
    slots = _read(handle, ctx_address + 0x68, 16)
    if not slots:
        return None
    for slot in struct.unpack("<QQ", slots):
        if not slot:
            continue
        pointers = _read(handle, slot, 0x18)
        if not pointers:
            continue
        aes_ptr, mac_ptr = struct.unpack("<QQ", pointers[8:0x18])
        if not aes_ptr or not mac_ptr:
            continue
        aes_raw = _read(handle, aes_ptr, 32)
        mac_raw = _read(handle, mac_ptr, 32)
        if aes_raw and mac_raw:
            return _xor(aes_raw), _xor(mac_raw)
    return None


def _scan_process(handle, targets: list[tuple[Path, list[Path], dict]],
                  log) -> None:
    seen: set[bytes] = set()
    multi = len(targets) > 1
    for base, size in _regions(handle):
        if size > 256 * 1024 * 1024:
            continue
        data = _read(handle, base, size)
        if not data:
            continue
        pos = 0
        while True:
            idx = data.find(ITER_PATTERN, pos)
            if idx < 0:
                break
            pos = idx + 1
            offset = idx - 0x04
            if offset < 0 or offset + CTX_NEED > len(data):
                continue
            if not _looks_like_ctx(data, offset):
                continue
            keys = _ctx_keys(handle, base + offset)
            if not keys:
                continue
            aes_key, mac_key = keys
            if aes_key in seen:
                continue
            seen.add(aes_key)
            for account_root, dbs, found in targets:
                for db in dbs:
                    if not db_page1_ok(db, aes_key):
                        continue
                    rel = db.relative_to(account_root).as_posix()
                    if rel in found:
                        continue
                    found[rel] = {
                        "aes": aes_key.hex(),
                        "mac": mac_key.hex() if db_mac_ok(db, mac_key) else None,
                        "salt": db.read_bytes()[:16].hex(),
                    }
                    label = f"{account_root.name}/{rel}" if multi else rel
                    log(f"  匹配 {label}")


def capture_keys_multi(account_roots: list[Path],
                       log=print) -> dict[Path, dict]:
    """扫描一次进程内存，同时匹配多个账号，返回 {账号根目录: 密钥表}。"""
    result: dict[Path, dict] = {}
    targets: list[tuple[Path, list[Path], dict]] = []
    for account_root in account_roots:
        root = account_root / "db_storage"
        dbs = [p for p in sorted(root.rglob("*.db"))
               if p.stat().st_size >= PAGE_SIZE]
        found: dict[str, dict] = {}
        result[account_root] = found
        if dbs:
            targets.append((account_root, dbs, found))
    if not targets:
        return result
    version = _log_version(log)
    pids = find_pids()
    if not pids:
        log("未发现运行中的微信进程")
        return result
    for pid in pids:
        handle = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ,
                                 False, pid)
        if not handle:
            log(f"无法读取进程 {pid}（请以管理员身份运行）")
            continue
        try:
            _scan_process(handle, targets, log)
        finally:
            k32.CloseHandle(handle)
    if not any(found for found in result.values()):
        note = version_note(version)
        if note:
            log(note)
        log("未能在任何数据库首页匹配到密钥；"
            "请确认微信已登录、数据目录正确，必要时以管理员身份运行")
    return result


def capture_keys(account_root: Path, log=print) -> dict[str, dict]:
    """扫描微信进程，返回 {相对库路径: {aes, mac, salt}}。"""
    return capture_keys_multi([account_root], log)[account_root]


def load_cache(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        from .store import unprotect

        return json.loads(unprotect(path.read_bytes()))
    except Exception:
        return {}


def save_cache(path: Path, keys: dict[str, dict]) -> None:
    from .store import protect

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(protect(json.dumps(keys, indent=2).encode("utf-8")))
