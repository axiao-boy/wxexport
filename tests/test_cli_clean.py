from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wxexport.cli import cmd_clean


def args_for(root: Path, out: Path, keys=False, export=False, yes=True):
    return SimpleNamespace(work_dir=root, out=out, keys=keys,
                           export=export, yes=yes)


class CleanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.out = self.root / "export"
        (self.root / "plain" / "Msg").mkdir(parents=True)
        (self.root / "plain" / "Msg" / "a.db").write_bytes(b"plain")
        (self.root / "key.bin").write_bytes(b"key")
        (self.root / "key4.wxid_x.bin").write_bytes(b"key4")
        (self.root / "image_key4.bin").write_bytes(b"img")
        (self.root / "media_index4_images.json").write_text("{}")
        self.out.mkdir()
        (self.out / "index.json").write_text("{}")

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_keeps_keys_and_export(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(cmd_clean(args_for(self.root, self.out)), 0)
        self.assertFalse((self.root / "plain").exists())
        self.assertFalse((self.root / "media_index4_images.json").exists())
        self.assertTrue((self.root / "key.bin").exists())
        self.assertTrue((self.root / "image_key4.bin").exists())
        self.assertTrue((self.out / "index.json").exists())

    def test_keys_flag_removes_keys(self):
        with redirect_stdout(io.StringIO()):
            cmd_clean(args_for(self.root, self.out, keys=True))
        for name in ("key.bin", "key4.wxid_x.bin", "image_key4.bin"):
            self.assertFalse((self.root / name).exists())

    def test_export_flag_removes_output(self):
        with redirect_stdout(io.StringIO()):
            cmd_clean(args_for(self.root, self.out, export=True))
        self.assertFalse(self.out.exists())

    def test_requires_yes_in_non_tty(self):
        with mock.patch("sys.stdin") as fake:
            fake.isatty.return_value = False
            with redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit):
                    cmd_clean(args_for(self.root, self.out, yes=False))
        self.assertTrue((self.root / "plain").exists())


if __name__ == "__main__":
    unittest.main()
