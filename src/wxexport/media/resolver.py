"""附件解析：路径定位、.dat 图片解密、SILK 语音、视频与文件复制。"""

from __future__ import annotations

import hashlib
import mimetypes
import os
import time
from pathlib import Path

from Crypto.Cipher import AES

from ..model.entities import Attachment, Message
from ..schema.codec import pb_strings
from ..schema.wechat3 import RawMessage

IMAGE_MAGIC = {
    b"\xff\xd8\xff": ".jpg",
    b"\x89PNG\r\n\x1a\n": ".png",
    b"GIF8": ".gif",
    b"BM": ".bmp",
    b"II*\x00": ".tif",
    b"MM\x00*": ".tif",
}

MIME_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".silk": "audio/silk",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".zip": "application/zip",
    ".rar": "application/vnd.rar",
    ".7z": "application/x-7z-compressed",
    ".txt": "text/plain",
}


def sniff_ext(data: bytes) -> str | None:
    for magic, ext in IMAGE_MAGIC.items():
        if data.startswith(magic):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] == b"\x1aE\xdf\xa3":
        return ".webm"
    if data[4:8] == b"ftyp":
        return ".mp4"
    return None


def _xor(data: bytes, key: int) -> bytes:
    return bytes(b ^ key for b in data)


def decode_image_dat(data: bytes, aeskey: str = "") -> tuple[bytes, str] | None:
    """解密微信图片 .dat；已是明文则原样返回。"""
    ext = sniff_ext(data)
    if ext:
        return data, ext

    # v1：单字节 XOR，用前 32 字节暴力识别
    for key in range(256):
        if sniff_ext(_xor(data[:32], key)):
            return _xor(data, key), sniff_ext(_xor(data[:32], key)) or ".jpg"

    # v2：AES-ECB，key 来自消息 XML 的 aeskey（16 字节）
    if aeskey and len(aeskey) == 32:
        try:
            key = bytes.fromhex(aeskey)
        except ValueError:
            return None
        for offset in (0, 6):
            body = data[offset:]
            body = body[: len(body) - len(body) % 16]
            try:
                plain = AES.new(key, AES.MODE_ECB).decrypt(body[:32])
            except Exception:
                continue
            if sniff_ext(plain):
                full = AES.new(key, AES.MODE_ECB).decrypt(body)
                return full, sniff_ext(plain) or ".jpg"
    return None


def _silk_via_pilk(blob: bytes) -> bytes | None:
    try:
        import io
        import tempfile
        import wave

        import pilk  # type: ignore
    except ImportError:
        return None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            silk_path = Path(tmp) / "voice.silk"
            pcm_path = Path(tmp) / "voice.pcm"
            silk_path.write_bytes(blob)
            pilk.decode(str(silk_path), str(pcm_path), 24000)
            pcm = pcm_path.read_bytes()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(24000)
            wav.writeframes(pcm)
        return buf.getvalue()
    except Exception:
        return None


def _silk_via_command(blob: bytes) -> bytes | None:
    """调用外部转码命令（``WXEXPORT_SILK_CMD``，支持 {in}/{out} 占位符）。"""
    template = os.environ.get("WXEXPORT_SILK_CMD", "").strip()
    if not template:
        return None
    import shlex
    import subprocess
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "voice.silk"
        dst = Path(tmp) / "voice.wav"
        src.write_bytes(blob)
        cmd = template.replace("{in}", str(src)).replace("{out}", str(dst))
        args = [part.strip('"') for part in shlex.split(cmd, posix=False)]
        try:
            subprocess.run(args, check=True, capture_output=True)
        except (OSError, subprocess.CalledProcessError):
            return None
        if dst.is_file() and dst.stat().st_size > 44:
            return dst.read_bytes()
    return None


def decode_silk(blob: bytes) -> tuple[bytes, str]:
    """SILK 转 WAV；优先 pilk，其次外部转码命令，均不可用时保留 .silk。"""
    if blob[:1] == b"\x02":
        blob = blob[1:]
    if not blob.startswith(b"#!SILK_V3"):
        return blob, ".silk"
    wav = _silk_via_pilk(blob) or _silk_via_command(blob)
    return (wav, ".wav") if wav else (blob, ".silk")


class MediaResolver:
    def __init__(self, account_root: Path, export_root: Path, schema,
                 enabled: bool = True):
        self.account_root = account_root
        self.export_root = export_root
        self.schema = schema
        self.enabled = enabled
        self.stats = {"saved": 0, "unresolved": 0, "skipped": 0}
        self.reason_stats = {"unresolved": {}, "partial": {}}

    # ---------- 路径 ----------
    def _display_path(self, path: Path) -> str:
        return path.relative_to(self.export_root).as_posix()

    def _within_account(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.account_root.resolve())
            return True
        except ValueError:
            return False

    def _find_file(self, ref: str) -> Path | None:
        ref = (ref or "").strip().replace("\\", "/")
        if not ref or len(ref) > 500:
            return None
        if ref.lower().startswith("file://"):
            ref = ref[7:]
        # BytesExtra 里的路径可能带 wxid 前缀或 protobuf 残留字节，从 FileStorage 起截取
        idx = ref.find("FileStorage/")
        if idx > 0:
            ref = ref[idx:]
        candidates: list[Path] = []
        if len(ref) > 2 and ref[1] == ":":
            candidates.append(Path(ref))
        else:
            rel = ref.lstrip("/")
            candidates.append(self.account_root / rel)
            if not rel.startswith("FileStorage/"):
                candidates.append(self.account_root / "FileStorage" / rel)
        for candidate in candidates:
            if candidate.is_file() and self._within_account(candidate):
                return candidate
        return None

    def _candidate_refs(self, raw: RawMessage) -> list[str]:
        refs = pb_strings(raw.extra)
        if raw.compress:
            refs.extend(pb_strings(raw.compress))
        # 保持顺序去重，优先看起来像文件路径的
        seen: set[str] = set()
        ordered: list[str] = []
        for ref in refs:
            if ref in seen:
                continue
            seen.add(ref)
            ordered.append(ref)
        ordered.sort(key=lambda r: 0 if ("\\" in r or "/" in r) else 1)
        return ordered

    # ---------- 落盘 ----------
    def _save(self, data: bytes, ext: str, media_dir: Path) -> tuple[str, str, int]:
        digest = hashlib.sha256(data).hexdigest()
        media_dir.mkdir(parents=True, exist_ok=True)
        target = media_dir / f"{digest[:16]}{ext}"
        if not target.exists():
            target.write_bytes(data)
        return self._display_path(target), digest, len(data)

    def _save_stream(self, path: Path, ext: str,
                     media_dir: Path) -> tuple[str, str, int]:
        """流式复制大文件，避免整体读入内存。"""
        media_dir.mkdir(parents=True, exist_ok=True)
        tmp = media_dir / f".part-{os.getpid()}-{time.monotonic_ns()}"
        digest = hashlib.sha256()
        size = 0
        try:
            with path.open("rb") as src, tmp.open("wb") as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    digest.update(chunk)
                    dst.write(chunk)
                    size += len(chunk)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        hex_digest = digest.hexdigest()
        target = media_dir / f"{hex_digest[:16]}{ext}"
        if target.exists():
            tmp.unlink()
        else:
            tmp.replace(target)
        return self._display_path(target), hex_digest, size

    # ---------- 主流程 ----------
    def resolve(self, message: Message, raw: RawMessage, media_dir: Path,
                conv=None) -> None:
        if not message.attachments:
            return
        if not self.enabled:
            for attachment in message.attachments:
                attachment.status = "skipped"
            self.stats["skipped"] += len(message.attachments)
            return

        refs = self._candidate_refs(raw)
        for attachment in message.attachments:
            try:
                self._resolve_one(message, attachment, raw, refs, media_dir)
            except Exception as exc:  # 单个附件失败不影响整体导出
                attachment.status = "unresolved"
                attachment.status_reason = attachment.status_reason or "error"
                attachment.detail = f"{attachment.detail or ''} {exc}".strip()
            self._record_status(attachment)

    def _record_status(self, attachment: Attachment) -> None:
        """累计成功/失败计数，并把失败原因写入 reason_stats。"""
        if attachment.status in ("ok", "partial"):
            self.stats["saved"] += 1
            if attachment.status == "partial":
                self._bump_reason("partial", attachment.status_reason)
            return
        self.stats["unresolved"] += 1
        self._bump_reason("unresolved", attachment.status_reason)

    def _bump_reason(self, bucket: str, reason: str | None) -> None:
        reason = reason or "other"
        counts = self.reason_stats[bucket]
        counts[reason] = counts.get(reason, 0) + 1

    def _resolve_one(self, message: Message, attachment: Attachment,
                     raw: RawMessage, refs: list[str], media_dir: Path) -> None:
        if attachment.kind == "voice":
            blob = self.schema.voice_blob(raw)
            if not blob:
                attachment.status = "unresolved"
                return
            data, ext = decode_silk(blob)
            rel, digest, size = self._save(data, ext, media_dir)
            attachment.path, attachment.sha256, attachment.size = rel, digest, size
            attachment.mime = MIME_BY_EXT.get(ext, "application/octet-stream")
            attachment.status = "ok"
            return

        if attachment.kind == "sticker":
            md5 = str(message.raw.get("md5") or attachment.detail or "").strip().upper()
            if len(md5) == 32:
                path = (self.account_root / "FileStorage" / "CustomEmotion"
                        / md5[:2] / md5)
                if path.is_file():
                    data = path.read_bytes()
                    ext = sniff_ext(data)
                    attachment.original = str(path)
                    if ext is None:
                        encrypted = data.startswith(b"V1MMWX")
                        ext = ".v1mmwx" if encrypted else ".bin"
                        attachment.path, attachment.sha256, attachment.size = self._save(
                            data, ext, media_dir
                        )
                        attachment.mime = "application/octet-stream"
                        attachment.detail = (
                            "V1MMWX 加密自定义表情，暂不支持离线解密；已保留原始数据"
                            if encrypted else "无法识别的自定义表情格式；已保留原始数据"
                        )
                        attachment.status = "unresolved"
                        return
                    attachment.path, attachment.sha256, attachment.size = self._save(
                        data, ext, media_dir
                    )
                    attachment.mime = MIME_BY_EXT.get(ext, "application/octet-stream")
                    attachment.status = "ok"
                    return
            attachment.status = "unresolved"
            return

        # 图片 / 视频 / 文件：按 BytesExtra 里出现的路径逐个尝试
        wanted = {".dat", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
        poster: Path | None = None
        for ref in refs:
            path = self._find_file(ref)
            if not path:
                continue
            suffix = path.suffix.lower()
            if attachment.kind == "image" and suffix not in wanted:
                continue
            if attachment.kind == "video":
                if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
                    poster = poster or path
                    continue
                if suffix not in {".mp4", ".mov", ".avi", ".mkv"}:
                    continue
            if attachment.kind == "file" and suffix in wanted:
                continue

            if attachment.kind == "image":
                decoded = decode_image_dat(path.read_bytes(),
                                           str(message.raw.get("aeskey") or ""))
                if not decoded:
                    continue
                data, ext = decoded
                attachment.path, attachment.sha256, attachment.size = self._save(
                    data, ext, media_dir
                )
            else:
                ext = suffix
                attachment.path, attachment.sha256, attachment.size = \
                    self._save_stream(path, ext, media_dir)
            attachment.mime = MIME_BY_EXT.get(ext) or mimetypes.guess_type(ext)[0] or \
                "application/octet-stream"
            attachment.original = str(path)
            attachment.status = "ok"
            if attachment.kind == "file":
                attachment.detail = attachment.detail or path.name
                if not message.title:
                    message.title = path.name
            return

        if attachment.kind == "video" and poster:
            data = poster.read_bytes()
            decoded = decode_image_dat(data)
            if decoded:
                data = decoded[0]
            attachment.path, attachment.sha256, attachment.size = self._save(
                data, ".jpg", media_dir
            )
            attachment.mime = "image/jpeg"
            attachment.original = str(poster)
            attachment.detail = "仅缩略图（视频未下载）"
            attachment.status = "partial"
            return

        attachment.status = "unresolved"
