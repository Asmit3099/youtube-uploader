import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from helpers import ProjectCase

from social_uploader import cli, library

ROOT = Path(__file__).resolve().parents[1]


class CliTest(ProjectCase):
    def run_cli(self, *argv):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"UPLOADER_ROOT": str(self.root)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_accounts_table(self):
        self.make_item("instagram:cooking", "x", caption="c")
        code, out = self.run_cli("accounts")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"instagram:cooking\s+1\s+0\s+@cooking_ig")
        self.assertIn("youtube:cooking", out)

    def test_list_and_check(self):
        self.make_item("youtube:cooking", "part-11", {"title": "Eleven"})
        code, out = self.run_cli("list", "youtube")
        self.assertIn("part-11", out)
        code, out = self.run_cli("check", "youtube:cooking", "part-1")
        self.assertEqual(code, 0)
        self.assertIn("title:     Eleven", out)

    def test_upload_requires_items_or_all(self):
        code, out = self.run_cli("upload", "youtube:cooking")
        self.assertEqual(code, 2)

    def test_upload_without_terminal_needs_yes(self):
        self.make_item("youtube:cooking", "v")
        with mock.patch("social_uploader.service.upload_items") as up:
            code, out = self.run_cli("upload", "youtube:cooking", "--all")
        self.assertEqual(code, 1)
        self.assertIn("-y", out)
        up.assert_not_called()

    def test_stage_command(self):
        f = self.root / "clip.mp4"
        f.write_bytes(b"0")
        code, out = self.run_cli("stage", str(f), "--to", "instagram:travel", "--to", "youtube")
        self.assertEqual(code, 0)
        self.assertEqual(len(library.items(self.settings, self.settings.resolve("youtube:cooking"))), 1)

    def test_config_error_exit_code(self):
        code, out = self.run_cli("list", "tiktok:x")
        self.assertEqual(code, 2)
        self.assertIn("Unknown platform", out)


class LegacyEntryPointTest(ProjectCase):
    def test_youtube_upload_dry_run_on_queue_folder(self):
        sys.path.insert(0, str(ROOT))
        import youtube_upload
        d = self.make_item("youtube:second", "legacy", {"title": "Old style"})
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"UPLOADER_ROOT": str(self.root)}), contextlib.redirect_stdout(out):
            code = youtube_upload.main([str(d), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("youtube:second", out.getvalue())   # account taken from the folder's location
        self.assertIn("Old style", out.getvalue())


if __name__ == "__main__":
    unittest.main()
