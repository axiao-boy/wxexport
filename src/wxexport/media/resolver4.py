"""微信 4.x 附件解析。

4.x 媒体目录与 3.x 不同：
- 图片：``msg/attach/<talker_md5>/<YYYY-MM>/Img/<hash>[_h|_t].dat``，
  旧格式是固定单字节 0x62 XOR；新格式（V2）是 AES-128-ECB 头 + 单字节 XOR 尾；
- 视频：``msg/video/<YYYY-MM>/<md5>.mp4`` 与 ``<md5>_thumb.jpg``（明文）；
- 文件：``msg/file/<YYYY-MM>/<原始文件名>``（明文）。

V2 图片的 AES key 由 ``md5(str(uin) + wxid)[:16]`` 派生，uin 不在库内。
优先从 ``%APPDATA%/Tencent/xwechat/net/kvcomm/key_<uin>_*`` 文件名读取，
再用目录名里的 ``md5(uin)[:4]`` 后缀和图片样本校验；失败才回退暴力反推。
密钥缓存到工作目录。
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import struct
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from Crypto.Cipher import AES

from ..model.entities import Attachment, Message
from ..schema.wechat3 import RawMessage
from . import emoticon4
from .resolver import (
    IMAGE_MAGIC,
    MIME_BY_EXT,
    MediaResolver,
    decode_image_dat,
    sniff_ext,
)

HEX = set("0123456789abcdef")

V2_MAGIC = b"\x07\x08V2\x08\x07"

# 判断 V2 AES 头是否解出图片时的额外魔数
EXTRA_MAGIC = (b"wxgf", b"BM", b"II*\x00", b"MM\x00*")

# 图片文件末尾特征，用于反推 XOR 尾部密钥
TAIL_MARKERS = (
    (b"\xff\xd9", 2),          # JPEG
    (b"\xae\x42\x60\x82", 4),  # PNG IEND
    (b"\x3b", 1),              # GIF
)

ACCOUNT_SUFFIX_RE = re.compile(r"^(?P<wxid>.+)_(?P<suffix>[0-9a-f]{4})$")

# 转发聊天记录附件目录：<talker_md5>/<YYYY-MM>/Rec/<hash>/{Img,F,V,Dat}
REC_NAME_RE = re.compile(r"^(\d+)(_t)?_W$", re.IGNORECASE)
REC_WINDOW = 3600  # 无条目数匹配时，文件时间与消息时间允许的最大偏差（秒）

# 表情缓存：cache/<月>/Emoticon/<xx>/<md5>、
# business/emoticon/{Persist,Thumb}/<xx>/<md5>[.thumb]
STICKER_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


def _looks_image(data: bytes) -> bool:
    if sniff_ext(data):
        return True
    return any(data.startswith(magic) for magic in EXTRA_MAGIC)


def _xor_key_from_tail(data: bytes) -> int | None:
    for marker, size in TAIL_MARKERS:
        if len(data) < size:
            continue
        tail = data[-size:]
        key = tail[0] ^ marker[0]
        if all(tail[i] ^ marker[i] == key for i in range(size)):
            return key
    return None


def decode_image_v4(data: bytes, aes_key: bytes | None,
                    xor_key: int | None = None) -> tuple[bytes, str] | None:
    """解密 4.x 图片 .dat（明文 / 旧 XOR / V2 混合格式）。"""
    ext = sniff_ext(data)
    if ext:
        return data, ext

    if data.startswith(V2_MAGIC):
        if aes_key is None:
            return None
        if len(data) < 15:
            return None
        aes_len, xor_len = struct.unpack("<II", data[6:14])
        body = data[15:]
        aligned = min(aes_len // 16 * 16 + 16, len(body))
        middle_end = max(len(body) - xor_len, 0)
        aes_size = min(aligned, middle_end)
        if aes_size < 16:
            return None
        try:
            plain = AES.new(aes_key, AES.MODE_ECB).decrypt(body[:aes_size])
        except ValueError:
            return None
        out = plain[:aes_len]
        if aes_size < middle_end:
            out += body[aes_size:middle_end]
        if xor_len:
            if xor_key is None:
                xor_key = _xor_key_from_tail(data)
            if xor_key is None:
                return None
            out += bytes(b ^ xor_key for b in body[middle_end:])
        ext = sniff_ext(out)
        return (out, ext) if ext else None

    return decode_image_dat(data)


def _md5_of_name(name: str) -> str | None:
    stem = name.split("_", 1)[0].split(".", 1)[0].lower()
    if len(stem) == 32 and all(ch in HEX for ch in stem):
        return stem
    return None


def uin_candidates() -> list[int]:
    """从 WeChat 4.x 的 kvcomm 缓存文件名里读取本机登录过的 uin。

    文件形如 ``key_1879941103_4065599541_..._ready.statistic``，按修改时间
    倒序返回，最近登录的账号排在前面。
    """
    base = Path(os.environ.get("APPDATA", "")) / "Tencent" / "xwechat" / "net" / "kvcomm"
    if not base.is_dir():
        return []
    found: dict[int, float] = {}
    for path in base.glob("key_*"):
        match = re.match(r"key_(\d+)_", path.name)
        if not match:
            continue
        try:
            value = int(match.group(1))
            mtime = path.stat().st_mtime
        except (ValueError, OSError):
            continue
        if value > 0:
            found[value] = max(found.get(value, 0), mtime)
    return [uin for uin, _ in sorted(found.items(), key=lambda kv: -kv[1])]


CDN_URL_RE = re.compile(
    rb"https?://[A-Za-z0-9_./:?&=%+~,\-]{20,2048}"
)
MAX_STICKER_SIZE = 64 * 1024 * 1024


def memory_sticker_urls() -> dict[str, list[str]]:
    """从运行中的微信进程读取表情临时 CDN 地址，按明文 MD5 分组。"""
    from ..key import memory4

    result: dict[str, list[str]] = {}
    for pid in memory4.find_pids(("Weixin.exe",)):
        handle = memory4.k32.OpenProcess(
            memory4.PROCESS_QUERY_INFORMATION | memory4.PROCESS_VM_READ,
            False, pid,
        )
        if not handle:
            continue
        try:
            for base, size in memory4._regions(handle):
                if size > 256 * 1024 * 1024:
                    continue
                data = memory4._read(handle, base, size)
                if not data:
                    continue
                for match in CDN_URL_RE.finditer(data):
                    url = match.group().decode("ascii", "ignore")
                    try:
                        parsed = urlsplit(url)
                        md5 = parse_qs(parsed.query).get("m", [""])[0].lower()
                    except ValueError:
                        continue
                    if ("stodownload" not in parsed.path
                            or not re.fullmatch(r"[0-9a-f]{32}", md5)):
                        continue
                    urls = result.setdefault(md5, [])
                    if url not in urls:
                        urls.append(url)
        finally:
            memory4.k32.CloseHandle(handle)
    return result


def fetch_sticker(url: str, expected_md5: str = "",
                  expected_size: int | None = None,
                  timeout: int = 15) -> tuple[bytes, str] | None:
    """下载并校验 CDN 表情；仅接受常见图片格式及匹配的明文 MD5。"""
    if urlsplit(url).scheme not in ("http", "https"):
        return None
    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=timeout) as response:
        data = response.read(MAX_STICKER_SIZE + 1)
    if not data or len(data) > MAX_STICKER_SIZE:
        return None
    if expected_size is not None and len(data) != expected_size:
        return None
    if (len(expected_md5) == 32
            and hashlib.md5(data).hexdigest() != expected_md5.lower()):
        return None
    ext = sniff_ext(data)
    if ext not in STICKER_EXT:
        return None
    return data, ext


class MediaResolver4(MediaResolver):
    """在 3.x 路径解析器基础上，按 4.x 目录规则查找附件。"""

    def __init__(self, account_root: Path, export_root: Path, schema,
                 enabled: bool = True, work_dir: Path | None = None,
                 log=None, download_stickers: bool = False,
                 emoticon_key: bytes | None = None,
                 emoticon_iv: bytes | None = None):
        super().__init__(account_root, export_root, schema, enabled)
        self.work_dir = work_dir
        self.log = log or (lambda _msg: None)
        self.download_stickers = download_stickers
        self._emoticon_key = emoticon_key
        self._emoticon_iv = emoticon_iv or emoticon4.DEFAULT_IV
        self._emoticon_loaded = emoticon_key is not None
        self._emoticon_persist = emoticon_key is not None
        self._memory_cdn_urls: dict[str, list[str]] | None = None
        self._sticker_downloads: dict[str, tuple[bytes, str] | None] = {}
        self._images: dict[str, list[Path]] | None = None
        self._videos: dict[str, dict[str, Path]] | None = None
        self._files: dict[str, list[Path]] | None = None
        self._image_key: bytes | None = None
        self._image_xor: int | None = None
        self._image_key_loaded = False
        self._rec_cache: dict[str, list[tuple[int, int, Path]]] = {}
        self._rec_used: set[Path] = set()
        self._stickers: dict[str, Path] | None = None

    # ---------- 转发聊天记录附件 ----------
    def resolve(self, message: Message, raw: RawMessage, media_dir: Path,
                conv=None) -> None:
        if (message.type == "forward" and self.enabled
                and not message.attachments and conv is not None):
            attachments = self._resolve_forward(raw, media_dir, conv)
            if attachments:
                message.attachments.extend(attachments)
                for attachment in attachments:
                    self._record_status(attachment)
                return
        super().resolve(message, raw, media_dir, conv)

    def _resolve_forward(self, raw: RawMessage, media_dir: Path,
                         conv) -> list[Attachment]:
        if not raw.create_time:
            return []
        folder = self._rec_folder(conv.username, raw.create_time,
                                  self._record_count(raw))
        if folder is None:
            return []
        self._rec_used.add(folder)
        return self._save_rec(folder, media_dir)

    @staticmethod
    def _record_count(raw: RawMessage) -> int:
        match = re.search(r'<datalist count="(\d+)"', raw.content or "")
        return int(match.group(1)) if match else 0

    def _rec_folders(self, talker_md5: str) -> list[tuple[int, int, Path]]:
        """返回 (最新文件时间, 条目数, 目录)，按会话缓存。"""
        if talker_md5 in self._rec_cache:
            return self._rec_cache[talker_md5]
        result: list[tuple[int, int, Path]] = []
        base = self.account_root / "msg" / "attach" / talker_md5
        if base.is_dir():
            for folder in base.glob("*/Rec/*"):
                if not folder.is_dir():
                    continue
                files = [p for p in folder.rglob("*") if p.is_file()]
                if not files:
                    continue
                try:
                    mtime = max(int(p.stat().st_mtime) for p in files)
                except OSError:
                    continue
                result.append((mtime, self._rec_count(folder), folder))
        self._rec_cache[talker_md5] = result
        return result

    @staticmethod
    def _rec_count(folder: Path) -> int:
        indices: set[int] = set()
        img = folder / "Img"
        if img.is_dir():
            for path in img.iterdir():
                match = REC_NAME_RE.match(path.name)
                if match:
                    indices.add(int(match.group(1)))
        for name in ("F", "Dat"):
            sub = folder / name
            if sub.is_dir():
                for entry in sub.iterdir():
                    if entry.is_dir() and entry.name.isdigit():
                        indices.add(int(entry.name))
        video = folder / "V"
        if video.is_dir():
            for path in video.iterdir():
                match = re.match(r"^(\d+)", path.stem)
                if match:
                    indices.add(int(match.group(1)))
        return max(indices) + 1 if indices else 0

    def _rec_folder(self, talker: str, created: int,
                    expected: int) -> Path | None:
        talker_md5 = hashlib.md5(talker.encode("utf-8")).hexdigest()
        month = datetime.fromtimestamp(created).strftime("%Y-%m")
        best: tuple[tuple[int, int, int], Path] | None = None
        for mtime, count, folder in self._rec_folders(talker_md5):
            if folder in self._rec_used:
                continue
            delta = abs(mtime - created)
            exact = bool(expected) and count == expected
            if not exact and delta > REC_WINDOW:
                continue
            folder_month = datetime.fromtimestamp(mtime).strftime("%Y-%m")
            score = (0 if exact else 1, 0 if folder_month == month else 1, delta)
            if best is None or score < best[0]:
                best = (score, folder)
        return best[1] if best else None

    def _save_rec(self, folder: Path, media_dir: Path) -> list[Attachment]:
        out: list[Attachment] = []
        img = folder / "Img"
        full: set[int] = set()
        thumbs: dict[int, Path] = {}
        if img.is_dir():
            for path in sorted(img.iterdir()):
                match = REC_NAME_RE.match(path.name)
                if not match or not path.is_file():
                    continue
                index = int(match.group(1))
                if match.group(2):
                    thumbs[index] = path
                else:
                    full.add(index)
                    attachment = self._save_rec_image(
                        path, media_dir, f"转发记录图片 #{index + 1}"
                    )
                    if attachment:
                        out.append(attachment)
        for index, path in sorted(thumbs.items()):
            if index in full:
                continue
            attachment = self._save_rec_image(
                path, media_dir,
                f"转发记录图片 #{index + 1}（仅缩略图）", partial=True
            )
            if attachment:
                out.append(attachment)

        for sub, kind in (("F", "file"), ("V", "video")):
            base = folder / sub
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*")):
                if not path.is_file():
                    continue
                ext = path.suffix.lower()
                if not ext:
                    ext = sniff_ext(path.read_bytes()[:32]) or ".bin"
                rel, digest, size = self._save_stream(path, ext, media_dir)
                out.append(Attachment(
                    kind=kind,
                    path=rel,
                    mime=MIME_BY_EXT.get(ext, "application/octet-stream"),
                    size=size,
                    sha256=digest,
                    original=str(path),
                    detail=path.name,
                ))
        return out

    def _save_rec_image(self, path: Path, media_dir: Path, detail: str,
                        partial: bool = False) -> Attachment | None:
        decoded = decode_image_dat(path.read_bytes(), "")
        if not decoded:
            return None
        data, ext = decoded
        rel, digest, size = self._save(data, ext, media_dir)
        return Attachment(
            kind="image",
            path=rel,
            mime=MIME_BY_EXT.get(ext, "application/octet-stream"),
            size=size,
            sha256=digest,
            original=str(path),
            detail=detail,
            status="partial" if partial else "ok",
        )

    # ---------- 索引 ----------
    def _index_cache_path(self, name: str) -> Path | None:
        if self.work_dir is None:
            return None
        return self.work_dir / f"media_index4_{name}.json"

    @staticmethod
    def _index_signature(base: Path) -> list:
        """用目录数量、文件数量和最大目录 mtime 判断索引是否失效。"""
        if not base.is_dir():
            return ["missing"]
        dirs = 0
        files = 0
        newest = 0
        for root, dirnames, filenames in os.walk(base):
            dirs += len(dirnames) + 1
            files += len(filenames)
            try:
                newest = max(newest, os.stat(root).st_mtime_ns)
            except OSError:
                pass
        return [dirs, files, newest]

    def _load_index(self, name: str, base: Path, signature: list):
        path = self._index_cache_path(name)
        if path is None or not path.exists():
            return None
        try:
            payload = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            return None
        if (
            payload.get("version") != 1
            or payload.get("account") != self.account_root.name
            or payload.get("signature") != signature
        ):
            return None
        return payload.get("data") or None

    def _save_index(self, name: str, base: Path, signature: list,
                    data: dict) -> None:
        path = self._index_cache_path(name)
        if path is None:
            return
        payload = {
            "version": 1,
            "account": self.account_root.name,
            "signature": signature,
            "data": data,
        }
        tmp = path.with_suffix(".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
            tmp.replace(path)
        except OSError:
            tmp.unlink(missing_ok=True)

    def _image_index(self) -> dict[str, list[Path]]:
        if self._images is not None:
            return self._images
        index: dict[str, list[Path]] = {}
        base = self.account_root / "msg" / "attach"
        signature = self._index_signature(base)
        cached = self._load_index("images", base, signature)
        if cached is not None:
            for md5, rels in cached.items():
                index[md5] = [base / rel for rel in rels]
            self._images = index
            return index
        if base.exists():
            for path in base.rglob("*"):
                if not path.is_file():
                    continue
                md5 = _md5_of_name(path.name)
                if md5:
                    index.setdefault(md5, []).append(path)
        self._images = index
        self._save_index("images", base, signature, {
            md5: [p.relative_to(base).as_posix() for p in paths]
            for md5, paths in index.items()
        })
        return index

    def _video_index(self) -> dict[str, dict[str, Path]]:
        if self._videos is not None:
            return self._videos
        index: dict[str, dict[str, Path]] = {}
        base = self.account_root / "msg" / "video"
        signature = self._index_signature(base)
        cached = self._load_index("videos", base, signature)
        if cached is not None:
            for md5, slot in cached.items():
                index[md5] = {key: base / rel for key, rel in slot.items()}
            self._videos = index
            return index
        if base.exists():
            for path in base.rglob("*"):
                if not path.is_file():
                    continue
                md5 = _md5_of_name(path.name)
                if not md5:
                    continue
                slot = index.setdefault(md5, {})
                if path.suffix.lower() in {".mp4", ".mov", ".mkv", ".avi"}:
                    slot["video"] = path
                elif path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
                    slot["thumb"] = path
        self._videos = index
        self._save_index("videos", base, signature, {
            md5: {key: p.relative_to(base).as_posix() for key, p in slot.items()}
            for md5, slot in index.items()
        })
        return index

    def _file_index(self) -> dict[str, list[Path]]:
        if self._files is not None:
            return self._files
        index: dict[str, list[Path]] = {}
        skip = {".dat", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp",
                ".mp4", ".mov", ".mkv", ".avi"}
        bases = (self.account_root / "msg" / "file",
                 self.account_root / "msg" / "attach")
        signature = [self._index_signature(base) for base in bases]
        cached = self._load_index("files", bases[0], signature)
        if cached is not None:
            for name, rels in cached.items():
                index[name] = [self.account_root / rel for rel in rels]
            self._files = index
            return index
        for base in bases:
            if not base.exists():
                continue
            for path in base.rglob("*"):
                if not path.is_file() or path.suffix.lower() in skip:
                    continue
                index.setdefault(path.name.lower(), []).append(path)
        self._files = index
        self._save_index("files", bases[0], signature, {
            name: [p.relative_to(self.account_root).as_posix() for p in paths]
            for name, paths in index.items()
        })
        return index

    # ---------- 表情缓存 ----------
    def _sticker_dirs(self) -> list[Path]:
        return [
            self.account_root / "business" / "emoticon" / "Persist",
            self.account_root / "cache",
            self.account_root / "business" / "emoticon" / "Thumb",
        ]

    def _sticker_index(self) -> dict[str, Path]:
        """按表情 md5 索引本地缓存，优先原图，其次 cache，最后缩略图。"""
        if self._stickers is not None:
            return self._stickers
        index: dict[str, Path] = {}
        bases = self._sticker_dirs()
        signature = [self._index_signature(base) for base in bases]
        cached = self._load_index("stickers", self.account_root, signature)
        if cached is not None:
            for md5, rel in cached.items():
                index[md5] = self.account_root / rel
            self._stickers = index
            return index
        for base in bases:
            if not base.is_dir():
                continue
            for path in base.rglob("*"):
                if not path.is_file():
                    continue
                if base.name == "cache" and "Emoticon" not in path.parts:
                    continue
                name = path.name
                if name.lower().endswith(".thumb"):
                    name = name[:-6]
                md5 = name.lower()
                if len(md5) == 32 and all(ch in HEX for ch in md5):
                    index.setdefault(md5, path)
        self._stickers = index
        self._save_index("stickers", self.account_root, signature, {
            md5: path.relative_to(self.account_root).as_posix()
            for md5, path in index.items()
        })
        return index

    def _load_emoticon_key(self) -> None:
        """加载表情缓存密钥：显式注入 > DPAPI 缓存。"""
        if self._emoticon_loaded:
            if self._emoticon_persist:
                emoticon4.save_cached(
                    self.work_dir, self.account_root.name,
                    self._emoticon_key, self._emoticon_iv,
                )
                self._emoticon_persist = False
            return
        self._emoticon_loaded = True
        cached = emoticon4.load_cached(self.work_dir, self.account_root.name)
        if cached:
            self._emoticon_key, self._emoticon_iv = cached

    def _decode_sticker(self, data: bytes,
                        md5: str | None = None
                        ) -> tuple[bytes, str, bool] | None:
        """返回 (明文, 扩展名, 是否离线解密)。"""
        ext = sniff_ext(data)
        if ext:
            return data, ext, False
        decoded = decode_image_dat(data)
        if decoded and decoded[1] in STICKER_EXT:
            return decoded[0], decoded[1], False
        self._load_emoticon_key()
        if self._emoticon_key is not None:
            result = emoticon4.decrypt_sticker(
                data, self._emoticon_key, self._emoticon_iv, md5
            )
            if result:
                return result[0], result[1], True
        return None

    def _save_sticker(self, path: Path, attachment: Attachment,
                      media_dir: Path, md5: str | None = None) -> None:
        data = path.read_bytes()
        decoded = self._decode_sticker(data, md5)
        if not decoded:
            attachment.path, attachment.sha256, attachment.size = self._save(
                data, ".bin", media_dir
            )
            attachment.mime = "application/octet-stream"
            attachment.original = str(path)
            attachment.status = "unresolved"
            attachment.status_reason = "encrypted_cache"
            detail = attachment.detail or ""
            attachment.detail = (
                f"{detail}（4.x 表情缓存为专用加密格式；提供 --emoticon-key "
                "后可离线解密；已保留原始数据）"
            ).strip()
            return
        data, ext, decrypted = decoded
        attachment.path, attachment.sha256, attachment.size = self._save(
            data, ext, media_dir
        )
        attachment.mime = MIME_BY_EXT.get(ext, "image/gif")
        attachment.original = str(path)
        attachment.status = "ok"
        attachment.status_reason = None
        if path.suffix.lower() == ".thumb":
            attachment.status = "partial"
            attachment.status_reason = "thumb_only"
            attachment.detail = "表情缩略图（原图未缓存）"
        elif decrypted:
            attachment.detail = "本地缓存离线解密"

    def _download_sticker(self, message: Message,
                          md5: str) -> tuple[bytes, str] | None:
        if not self.download_stickers:
            return None
        if md5 in self._sticker_downloads:
            return self._sticker_downloads[md5]
        expected_size = message.raw.get("size")
        if not isinstance(expected_size, int):
            expected_size = None

        def attempt(urls: list[str]) -> tuple[bytes, str] | None:
            for url in urls:
                try:
                    decoded = fetch_sticker(url, md5, expected_size)
                except Exception:
                    continue
                if decoded:
                    return decoded
            return None

        direct = str(message.raw.get("cdn_url") or "").strip()
        decoded = attempt([direct]) if direct else None
        if decoded is None:
            if self._memory_cdn_urls is None:
                try:
                    self._memory_cdn_urls = memory_sticker_urls()
                except Exception:
                    self._memory_cdn_urls = {}
            decoded = attempt(self._memory_cdn_urls.get(md5, []))
        self._sticker_downloads[md5] = decoded
        return decoded

    def _save_sticker_cdn(self, message: Message, attachment: Attachment,
                          md5: str, media_dir: Path) -> bool:
        decoded = self._download_sticker(message, md5)
        if decoded is None:
            return False
        data, ext = decoded
        attachment.path, attachment.sha256, attachment.size = self._save(
            data, ext, media_dir
        )
        attachment.mime = MIME_BY_EXT.get(ext, "image/gif")
        attachment.original = f"cdn:{md5}"
        attachment.detail = "CDN 下载的明文表情"
        attachment.status = "ok"
        attachment.status_reason = None
        return True

    # ---------- 图片密钥 ----------
    @property
    def _image_key_path(self) -> Path | None:
        if self.work_dir is None:
            return None
        return self.work_dir / "image_key4.bin"

    def _load_image_key(self) -> None:
        if self._image_key_loaded:
            return
        self._image_key_loaded = True
        path = self._image_key_path
        if path is None or not path.exists():
            return
        try:
            from ..key import store as key_store

            payload = json.loads(key_store.unprotect(path.read_bytes()))
        except Exception:
            return
        if payload.get("account") != self.account_root.name:
            return
        try:
            self._image_key = bytes.fromhex(payload["aes"])
        except (KeyError, ValueError):
            return
        self._image_xor = payload.get("xor")

    def _save_image_key(self, uin: int, wxid: str, aes_key: bytes,
                        xor_key: int | None) -> None:
        path = self._image_key_path
        if path is None:
            return
        payload = {
            "account": self.account_root.name,
            "uin": uin,
            "wxid": wxid,
            "aes": aes_key.hex(),
            "xor": xor_key,
        }
        try:
            from ..key import store as key_store

            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(key_store.protect(json.dumps(payload).encode()))
        except Exception:
            pass

    def _ensure_image_key(self, data: bytes) -> None:
        """确保 V2 图片密钥可用；首次调用会按目录后缀反推 uin（约 20 秒）。"""
        self._load_image_key()
        sample = data[15:31]
        if self._image_key is not None and len(sample) == 16:
            try:
                if _looks_image(AES.new(self._image_key, AES.MODE_ECB).decrypt(sample)):
                    return
            except ValueError:
                pass
            self._image_key = None

        match = ACCOUNT_SUFFIX_RE.match(self.account_root.name)
        if not match:
            return
        wxid = match.group("wxid")
        suffix = match.group("suffix")
        xor_key = _xor_key_from_tail(data)

        def try_uin(uin: int) -> bytes | None:
            if not hashlib.md5(str(uin).encode()).hexdigest().startswith(suffix):
                return None
            aes_key = hashlib.md5(
                (str(uin) + wxid).encode()
            ).hexdigest()[:16].encode()
            try:
                if _looks_image(AES.new(aes_key, AES.MODE_ECB).decrypt(sample)):
                    return aes_key
            except ValueError:
                pass
            return None

        for uin in uin_candidates():
            aes_key = try_uin(uin)
            if aes_key:
                self._image_key = aes_key
                self._image_xor = xor_key
                self._save_image_key(uin, wxid, aes_key, xor_key)
                self.log(f"已从 WeChat 缓存识别 uin={uin}，取得 4.x 图片密钥")
                return

        self.log(f"正在推导 4.x 图片密钥（账号后缀 {suffix}）……")
        for uin in range(xor_key, 1 << 32, 256):
            aes_key = try_uin(uin)
            if aes_key:
                self._image_key = aes_key
                self._image_xor = xor_key
                self._save_image_key(uin, wxid, aes_key, xor_key)
                self.log(f"已获取 4.x 图片密钥（uin={uin}）")
                return

    # ---------- 选择 ----------
    @staticmethod
    def _image_rank(path: Path) -> tuple[int, int]:
        name = path.name.lower()
        if name.endswith("_h") or name.endswith("_h.dat"):
            rank = 0
        elif name.endswith("_w") or name.endswith("_w.dat"):
            rank = 1
        elif "_t_" in name:
            rank = 2
        else:
            rank = 3
        return rank, -path.stat().st_size

    def _best_image(self, md5: str) -> tuple[Path, bool] | None:
        candidates = self._image_index().get(md5)
        if not candidates:
            return None
        path = sorted(candidates, key=self._image_rank)[0]
        is_thumb = "_t_" in path.name.lower()
        return path, is_thumb

    def _save_image(self, path: Path, attachment: Attachment, media_dir: Path,
                    thumb: bool = False) -> None:
        data = path.read_bytes()
        if data.startswith(V2_MAGIC):
            self._ensure_image_key(data)
            decoded = decode_image_v4(data, self._image_key, self._image_xor)
        else:
            decoded = decode_image_dat(data)
        if not decoded:
            attachment.status = "unresolved"
            attachment.original = str(path)
            if data.startswith(V2_MAGIC) and self._image_key is None:
                attachment.detail = "4.x V2 图片密钥未获取"
            return
        data, ext = decoded
        attachment.path, attachment.sha256, attachment.size = self._save(
            data, ext, media_dir
        )
        attachment.mime = MIME_BY_EXT.get(ext, "image/jpeg")
        attachment.original = str(path)
        attachment.status = "ok"
        if thumb:
            attachment.detail = "缩略图（原图未下载）"

    def _resource_hash(self, message: Message) -> str | None:
        lookup = getattr(self.schema, "media_hash", None)
        if lookup is None:
            return None
        try:
            return lookup(
                server_id=message.server_id,
                local_id=message.raw.get("local_id"),
                create_time=message.raw.get("create_time"),
            )
        except Exception:
            return None

    # ---------- 主流程 ----------
    def _resolve_one(self, message: Message, attachment: Attachment,
                     raw: RawMessage, refs: list[str], media_dir: Path) -> None:
        if attachment.kind in ("image", "sticker"):
            xml_md5 = str(
                message.raw.get("md5")
                or message.raw.get("cdnthumbmd5")
                or attachment.detail
                or ""
            ).strip().lower()
            if attachment.kind == "sticker" and len(xml_md5) == 32:
                sticker = self._sticker_index().get(xml_md5)
                if sticker is not None:
                    self._save_sticker(sticker, attachment, media_dir, xml_md5)
                    if attachment.status != "ok":
                        self._save_sticker_cdn(
                            message, attachment, xml_md5, media_dir
                        )
                    return
            candidates: list[str] = []
            resource = self._resource_hash(message)
            if resource:
                candidates.append(resource)
            if len(xml_md5) == 32 and xml_md5 not in candidates:
                candidates.append(xml_md5)
            found = None
            for md5 in candidates:
                found = self._best_image(md5)
                if found:
                    break
            if found:
                self._save_image(found[0], attachment, media_dir, found[1])
                if attachment.kind == "sticker":
                    if (attachment.status != "ok"
                            and self._save_sticker_cdn(
                                message, attachment, xml_md5, media_dir)):
                        return
                    if attachment.status != "ok":
                        attachment.status_reason = (
                            attachment.status_reason or "encrypted_cache"
                        )
            else:
                if (attachment.kind == "sticker"
                        and self._save_sticker_cdn(
                            message, attachment, xml_md5, media_dir)):
                    return
                attachment.status = "unresolved"
                if attachment.kind == "sticker":
                    attachment.status_reason = (
                        "download_failed" if self.download_stickers
                        else "not_downloaded"
                    )
                    attachment.detail = (
                        f"{attachment.detail or ''}（表情原图未在本地缓存中找到）"
                    ).strip()
            return

        if attachment.kind == "video":
            md5 = str(message.raw.get("md5") or "").strip().lower()
            slot = self._video_index().get(md5, {}) if len(md5) == 32 else {}
            video = slot.get("video")
            if video:
                attachment.path, attachment.sha256, attachment.size = \
                    self._save_stream(video, video.suffix.lower(), media_dir)
                attachment.mime = MIME_BY_EXT.get(
                    video.suffix.lower(), "video/mp4"
                )
                attachment.original = str(video)
                attachment.status = "ok"
                return
            thumb = slot.get("thumb")
            if thumb:
                data = thumb.read_bytes()
                decoded = decode_image_dat(data)
                if decoded:
                    data = decoded[0]
                attachment.path, attachment.sha256, attachment.size = self._save(
                    data, ".jpg", media_dir
                )
                attachment.mime = "image/jpeg"
                attachment.original = str(thumb)
                attachment.detail = "仅缩略图（视频未下载）"
                attachment.status = "partial"
                return
            attachment.status = "unresolved"
            return

        if attachment.kind == "file":
            name = (message.title or attachment.detail or "").strip()
            candidates = self._file_index().get(name.lower(), [])
            if not candidates:
                attachment.status = "unresolved"
                return
            path = max(candidates, key=lambda p: p.stat().st_size)
            suffix = path.suffix.lower()
            attachment.path, attachment.sha256, attachment.size = \
                self._save_stream(path, suffix, media_dir)
            attachment.mime = MIME_BY_EXT.get(suffix) or \
                mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            attachment.original = str(path)
            attachment.detail = attachment.detail or path.name
            attachment.status = "ok"
            if not message.title:
                message.title = path.name
            return

        if attachment.kind == "voice":
            # 语音数据来自 media_0.db VoiceInfo，复用 3.x 的 SILK 转换逻辑
            super()._resolve_one(message, attachment, raw, refs, media_dir)
            return

        attachment.status = "unresolved"
