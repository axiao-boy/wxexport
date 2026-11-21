"""SQLCipher 页级解密。

微信 3.x 使用 SQLCipher（page_size=4096，reserve=48，PBKDF2-HMAC-SHA1 64000 轮）：
- 首页前 16 字节为 salt（明文），其后为密文；
- 每页末尾 48 字节 = 16 字节 IV + 20 字节 HMAC-SHA1 + 12 字节填充。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

SQLITE_MAGIC = b"SQLite format 3\x00"


@dataclass(frozen=True)
class CipherProfile:
    name: str
    page_size: int
    reserve: int
    kdf_iter: int
    kdf_digest: str
    mac_mode: str          # "pbkdf2_2" | "split_kdf"
    hmac_digest: str | None
    hmac_size: int

    def derive(self, passphrase: bytes, salt: bytes) -> tuple[bytes, bytes]:
        if self.mac_mode == "split_kdf":
            material = hashlib.pbkdf2_hmac(
                self.kdf_digest, passphrase, salt, self.kdf_iter, 64
            )
            return material[:32], material[32:64]

        enc_key = hashlib.pbkdf2_hmac(
            self.kdf_digest, passphrase, salt, self.kdf_iter, 32
        )
        mac_salt = bytes(b ^ 0x3A for b in salt)
        mac_key = hashlib.pbkdf2_hmac("sha1", enc_key, mac_salt, 2, 32)
        return enc_key, mac_key

    @property
    def iv_offset(self) -> int:
        return self.hmac_size + 12 if self.reserve == 48 else self.reserve - 16


# 微信 3.x（SQLCipher 3 参数）
WECHAT3 = CipherProfile(
    name="wechat3-sqlcipher3",
    page_size=4096,
    reserve=48,
    kdf_iter=64000,
    kdf_digest="sha1",
    mac_mode="pbkdf2_2",
    hmac_digest="sha1",
    hmac_size=20,
)

# 标准 SQLCipher 4 参数，作为兜底
SQLCIPHER4 = CipherProfile(
    name="sqlcipher4",
    page_size=4096,
    reserve=80,
    kdf_iter=256000,
    kdf_digest="sha512",
    mac_mode="split_kdf",
    hmac_digest="sha512",
    hmac_size=64,
)

PROFILES: tuple[CipherProfile, ...] = (WECHAT3, SQLCIPHER4)


class DecryptError(Exception):
    pass


def parse_key(key: str) -> bytes:
    """接受 32/64 位 hex 字符串，返回 PBKDF2 口令字节。"""
    key = key.strip()
    if key.startswith("x'") and key.endswith("'"):
        key = key[2:-1]
    try:
        raw = bytes.fromhex(key)
    except ValueError as exc:
        raise DecryptError(f"密钥不是合法 hex：{key[:8]}...") from exc
    if len(raw) not in (16, 32):
        raise DecryptError(f"密钥长度应为 16 或 32 字节，实际 {len(raw)}")
    return raw


def _split_cache(profile: CipherProfile, passphrase: bytes, salt: bytes):
    return profile.derive(passphrase, salt)


def probe(passphrase: bytes, page: bytes, profile: CipherProfile) -> bool:
    """用首页密文验证密钥是否正确：校验 HMAC，或解密后出现 SQLite 头部字段。"""
    if len(page) < profile.page_size:
        return False
    salt = page[:16]
    try:
        enc_key, mac_key = _split_cache(profile, passphrase, salt)
        iv_start = profile.page_size - profile.reserve
        iv = page[iv_start:iv_start + 16]
        body = page[16:iv_start]
        if profile.hmac_digest:
            expect = _hmac(profile, mac_key, body, iv, 1)
            got = page[iv_start + 16:iv_start + 16 + profile.hmac_size]
            if expect == got:
                return True
        plain = AES.new(enc_key, AES.MODE_CBC, iv).decrypt(body)
    except Exception:
        return False
    # 首页明文从 SQLite 头第 16 字节开始（前 16 字节被 salt 占据）
    declared = int.from_bytes(plain[0:2], "big")
    reserved = plain[4]
    return (declared in {512, 1024, 2048, 4096, 8192, 16384, 32768, 65536}
            and reserved == profile.reserve)


def detect_profile(passphrase: bytes, db_path: Path,
                   profiles: tuple[CipherProfile, ...] = PROFILES) -> CipherProfile | None:
    with open(db_path, "rb") as fh:
        head = fh.read(4096)
    for profile in profiles:
        if probe(passphrase, head, profile):
            return profile
    return None


def _hmac(profile: CipherProfile, mac_key: bytes, ciphertext: bytes,
          iv: bytes, page_no: int) -> bytes:
    """SQLCipher 单页 MAC = HMAC(mac_key, 密文 || IV || 页码小端 4 字节)。"""
    if not profile.hmac_digest:
        return b""
    import hmac as _hmac_mod

    msg = ciphertext + iv + page_no.to_bytes(4, "little")
    return _hmac_mod.new(mac_key, msg, profile.hmac_digest).digest()[:profile.hmac_size]


def decrypt_database(src: Path, dst: Path, passphrase: bytes,
                     profile: CipherProfile, verify: bool = False) -> dict:
    """逐页解密为明文 SQLite；返回坏页等统计。"""
    src_size = src.stat().st_size
    page_size = profile.page_size
    salt = b""
    enc_key = mac_key = b""
    bad_pages: list[int] = []
    written = 0

    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        first = fin.read(page_size)
        if len(first) < page_size:
            raise DecryptError(f"{src.name} 过小，不是有效数据库")
        salt = first[:16]
        enc_key, mac_key = profile.derive(passphrase, salt)

        page_no = 0
        page = first
        while page:
            size = len(page)
            if size < profile.reserve + 32:
                bad_pages.append(page_no)
                break
            start = 16 if page_no == 0 else 0
            body = page[start:size - profile.reserve]
            iv = page[size - profile.reserve:size - profile.reserve + 16]
            try:
                plain = AES.new(enc_key, AES.MODE_CBC, iv).decrypt(body)
                if verify and profile.hmac_digest:
                    expect = _hmac(profile, mac_key, body, iv, page_no + 1)
                    off = size - profile.reserve + 16
                    got = page[off:off + profile.hmac_size]
                    if expect != got:
                        raise DecryptError("hmac mismatch")
                plain = _restore_page(plain, page_no, profile, size)
                fout.write(plain)
                written += len(plain)
            except Exception:
                bad_pages.append(page_no)
                fout.write(b"\x00" * page_size)
                written += page_size
            page_no += 1
            page = fin.read(page_size)

    return {
        "db": src.name,
        "pages": page_no,
        "bytes": written,
        "bad_pages": bad_pages,
        "src_bytes": src_size,
    }


def _restore_page(plain: bytes, page_no: int, profile: CipherProfile, size: int) -> bytes:
    """把解密出的片段还原成 SQLite 期望的整页长度。

    首页明文只从文件头第 16 字节开始（前 16 字节是 salt），需要补回 magic；
    每页末尾的 reserve 区域 SQLite 不解释，补零即可保持页长一致。
    """
    if page_no == 0:
        return SQLITE_MAGIC + plain + b"\x00" * profile.reserve
    return plain + b"\x00" * profile.reserve


def unpad_or_none(data: bytes) -> bytes | None:
    try:
        return unpad(data, 16)
    except ValueError:
        return None
