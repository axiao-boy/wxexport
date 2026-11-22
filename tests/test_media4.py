from __future__ import annotations

import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from Crypto.Cipher import AES

from wxexport.media.resolver4 import (
    V2_MAGIC, _md5_of_name, decode_image_v4, uin_candidates,
)
from wxexport.schema.wechat4 import _infer_type


class Media4Test(unittest.TestCase):
    def test_v2_image_aes_and_xor_tail(self):
        key = b"0123456789abcdef"
        jpeg = b"\xff\xd8\xff\xe0" + b"x" * 12
        ciphertext = AES.new(key, AES.MODE_ECB).encrypt(jpeg)
        xor_key = 0x5A
        tail = bytes(value ^ xor_key for value in b"\xff\xd9")
        data = (
            V2_MAGIC
            + struct.pack("<II", 16, len(tail))
            + b"\x01"
            + ciphertext
            + tail
        )
        result = decode_image_v4(data, key)
        self.assertIsNotNone(result)
        plain, ext = result
        self.assertEqual(ext, ".jpg")
        self.assertEqual(plain, jpeg + b"\xff\xd9")

    def test_v2_requires_key(self):
        data = V2_MAGIC + struct.pack("<II", 16, 0) + b"\x01" + b"0" * 16
        self.assertIsNone(decode_image_v4(data, None))

    def test_md5_name(self):
        value = "a" * 32
        self.assertEqual(_md5_of_name(value + "_h.dat"), value)
        self.assertEqual(_md5_of_name(value.upper() + ".dat"), value)
        self.assertIsNone(_md5_of_name("not-a-hash_h.dat"))

    def test_infer_type(self):
        self.assertEqual(_infer_type(1, "<img md5='x'/>"), 3)
        self.assertEqual(_infer_type(1, "<appmsg>"), 49)
        self.assertEqual(_infer_type(1, "<voicemsg/>"), 34)
        self.assertEqual(_infer_type(1, "plain text"), 1)

    def test_uin_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "Tencent" / "xwechat" / "net" / "kvcomm"
            base.mkdir(parents=True)
            old = base / "key_111_1_ready.statistic"
            new = base / "key_222_2_ready.statistic"
            old.write_text("")
            new.write_text("")
            os.utime(old, (1000, 1000))
            os.utime(new, (2000, 2000))
            with mock.patch.dict(os.environ, {"APPDATA": tmp}):
                self.assertEqual(uin_candidates(), [222, 111])


if __name__ == "__main__":
    unittest.main()
