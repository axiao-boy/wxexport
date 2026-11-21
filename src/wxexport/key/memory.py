"""从运行中的微信进程内存里读取 SQLCipher 密钥。

微信 3.x 真正的密钥是内存里的 32 字节二进制（不是 hex 字符串）。取法有两种：
1. 偏移法：WeChatWin.dll 基址 + 版本偏移 → 解引用得到 key 指针 → 读 32 字节；
2. 邻域搜索：在 WeChatWin.dll 映像里搜 "iphone\\0"/"android\\0"/"ipad\\0"，
   以出现位置为起点按指针宽度步长回溯读取 32 字节，用真实数据库校验。

两种方式拿到 32 字节后用 PBKDF2-HMAC-SHA1/64000 即可解密。
"""

from __future__ import annotations

import ctypes
import json
from ctypes import wintypes
from pathlib import Path

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
MEM_COMMIT = 0x1000
MEM_IMAGE = 0x1000000
MEM_PRIVATE = 0x20000
MEM_MAPPED = 0x40000
PAGE_GUARD = 0x100
PAGE_NOACCESS = 0x01
READABLE = {0x02, 0x04, 0x08, 0x20, 0x40, 0x80}

TH32CS_SNAPPROCESS = 0x00000002
MAX_PATH = 260
LIST_MODULES_ALL = 0x03
OFFSETS_FILE = Path(__file__).with_name("offsets.json")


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


class MEMORY_BASIC_INFORMATION32(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", wintypes.DWORD),
        ("AllocationBase", wintypes.DWORD),
        ("AllocationProtect", wintypes.DWORD),
        ("RegionSize", wintypes.DWORD),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
    ]


class MODULEINFO(ctypes.Structure):
    _fields_ = [
        ("lpBaseOfDll", ctypes.c_void_p),
        ("SizeOfImage", wintypes.DWORD),
        ("EntryPoint", ctypes.c_void_p),
    ]


k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.VirtualQueryEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                               ctypes.c_size_t]
k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                  ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
k32.OpenProcess.restype = wintypes.HANDLE

psapi = ctypes.WinDLL("psapi", use_last_error=True)


def find_pids(exe_name: str = "WeChat.exe") -> list[int]:
    snapshot = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == -1:
        return []
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    pids: list[int] = []
    try:
        ok = k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == exe_name.lower():
                pids.append(entry.th32ProcessID)
            ok = k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snapshot)
    return pids


def open_process(pid: int):
    handle = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        raise PermissionError(
            "无法读取微信进程内存（OpenProcess 失败），请以管理员身份运行，"
            "或使用 --key 手工指定密钥"
        )
    return handle


def read_memory(handle, address: int, size: int) -> bytes | None:
    buf = ctypes.create_string_buffer(size)
    read = ctypes.c_size_t()
    ok = k32.ReadProcessMemory(handle, ctypes.c_void_p(address), buf, size,
                               ctypes.byref(read))
    if not ok or read.value != size:
        return None
    return buf.raw[:size]


def _iter_regions(handle) -> list[tuple[int, int]]:
    regions: list[tuple[int, int]] = []
    is64 = ctypes.sizeof(ctypes.c_void_p) == 8
    mbi = MEMORY_BASIC_INFORMATION64() if is64 else MEMORY_BASIC_INFORMATION32()
    address = 0
    size = ctypes.sizeof(mbi)
    max_address = 0x7FFFFFFFFFFF if is64 else 0x7FFFFFFF
    while address < max_address:
        got = k32.VirtualQueryEx(handle, ctypes.c_void_p(address), ctypes.byref(mbi), size)
        if not got:
            break
        base = mbi.BaseAddress
        region = mbi.RegionSize
        protect = mbi.Protect
        if (
            mbi.State == MEM_COMMIT
            and mbi.Type in (MEM_PRIVATE, MEM_MAPPED, MEM_IMAGE)
            and (protect & 0xFF) in READABLE
            and not (protect & PAGE_GUARD)
            and protect != PAGE_NOACCESS
            and region > 0
        ):
            regions.append((base, region))
        address = base + region
        if address <= base:
            break
    return regions


def module_info(handle) -> tuple[int, int] | None:
    """返回 WeChatWin.dll 的 (基址, 映像大小)。"""
    needed = wintypes.DWORD()
    if not psapi.EnumProcessModulesEx(handle, None, 0, ctypes.byref(needed),
                                      LIST_MODULES_ALL):
        return None
    count = needed.value // ctypes.sizeof(ctypes.c_void_p)
    if count <= 0:
        return None
    modules = (ctypes.c_void_p * count)()
    if not psapi.EnumProcessModulesEx(handle, modules, ctypes.sizeof(modules),
                                      ctypes.byref(needed), LIST_MODULES_ALL):
        return None
    info = MODULEINFO()
    for mod in modules:
        if not mod:
            continue
        if not psapi.GetModuleInformation(handle, ctypes.c_void_p(mod),
                                         ctypes.byref(info),
                                         ctypes.sizeof(info)):
            continue
        name_buf = ctypes.create_unicode_buffer(MAX_PATH)
        if not psapi.GetModuleBaseNameW(handle, ctypes.c_void_p(mod), name_buf,
                                        MAX_PATH):
            continue
        if name_buf.value.lower() == "wechatwin.dll":
            return int(info.lpBaseOfDll), int(info.SizeOfImage)
    return None


def key_by_offsets(handle, base: int, offset: int, addr_len: int = 8) -> bytes | None:
    """按 WeChatWin.dll 基址偏移取 key：先解引用指针，再读 32 字节。"""
    ptr = read_memory(handle, base + offset, addr_len)
    if not ptr:
        return None
    address = int.from_bytes(ptr, "little")
    if not address:
        return None
    return read_memory(handle, address, 32)


def key_by_neighbourhood(handle, base: int, size: int,
                         db_path: Path) -> bytes | None:
    """在 WeChatWin.dll 映像里按设备类型标记回溯找 key。"""
    from ..crypto.profiles import WECHAT3, probe

    with open(db_path, "rb") as fh:
        head = fh.read(WECHAT3.page_size)

    markers = (b"iphone\x00", b"android\x00", b"ipad\x00")
    limit = base + size
    # 逐个可读区间读取，避免跨区间读取失败
    regions = [
        (start, min(region, limit - start))
        for start, region in _iter_regions(handle)
        if base <= start < limit and region > 0
    ]
    for addr_len in (8, 4):
        hits: list[int] = []
        for start, region in regions:
            data = read_memory(handle, start, region)
            if not data:
                continue
            for marker in markers:
                pos = 0
                while True:
                    idx = data.find(marker, pos)
                    if idx < 0:
                        break
                    hits.append(start + idx)
                    pos = idx + 1
        if not hits:
            continue
        for hit in sorted(hits, reverse=True):
            for address in range(hit, hit - 8000, -addr_len):
                key = read_memory(handle, address, 32)
                if key and probe(key, head, WECHAT3):
                    return key
    return None


def load_offsets(version: str | None) -> list[int]:
    if not version or not OFFSETS_FILE.exists():
        return []
    try:
        table = json.loads(OFFSETS_FILE.read_text("utf-8"))
    except Exception:
        return []
    offset = table.get(version.strip())
    return [int(offset)] if offset else []


def find_key_from_memory(db_path: Path, version: str | None = None) -> bytes | None:
    """依次用偏移法与邻域搜索读取 32 字节密钥，找不到返回 None。"""
    from ..crypto.profiles import WECHAT3, probe

    pids = find_pids("WeChat.exe")
    if not pids:
        raise RuntimeError("未找到运行中的 WeChat.exe，请先登录微信")

    with open(db_path, "rb") as fh:
        head = fh.read(WECHAT3.page_size)

    offsets = load_offsets(version)
    for pid in pids:
        handle = open_process(pid)
        try:
            info = module_info(handle)
            if not info:
                continue
            base, size = info
            for offset in offsets:
                key = key_by_offsets(handle, base, offset)
                if key and probe(key, head, WECHAT3):
                    return key
            key = key_by_neighbourhood(handle, base, size, db_path)
            if key and probe(key, head, WECHAT3):
                return key
        finally:
            k32.CloseHandle(handle)
    return None
