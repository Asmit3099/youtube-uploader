import json
import os
import unittest

from helpers import ProjectCase

from social_uploader import library
from social_uploader.config import ConfigError


class LibraryTest(ProjectCase):
    def test_queue_layout(self):
        a = self.settings.resolve("instagram:cooking")
        self.assertEqual(self.settings.queue_dir(a, "uploaded"), self.root / "media" / "instagram" / "cooking" / "uploaded")
        self.assertTrue(self.settings.queue_dir(a, "pending").is_dir())

    def test_find_exact_prefix_and_ambiguous(self):
        for n in ("part-11", "part-12", "intro-03_x"):
            self.make_item("youtube:cooking", n)
        a = self.settings.resolve("youtube:cooking")
        self.assertEqual(library.find(self.settings, a, "part-11").name, "part-11")
        self.assertEqual(library.find(self.settings, a, "intro-03").name, "intro-03_x")
        with self.assertRaises(ConfigError):
            library.find(self.settings, a, "part-1")      # ambiguous
        with self.assertRaises(ConfigError):
            library.find(self.settings, a, "nothing")

    def test_mark_uploaded_moves_and_avoids_collisions(self):
        a = self.settings.resolve("youtube:cooking")
        self.make_item("youtube:cooking", "v1")
        self.make_item("youtube:cooking", "v1", status="uploaded")
        item = library.find(self.settings, a, "v1")
        moved = library.mark_uploaded(self.settings, item)
        self.assertEqual(moved.status, "uploaded")
        self.assertFalse(item.path.exists())
        self.assertTrue(moved.name.startswith("v1-"))     # existing v1 kept, new one suffixed

    def test_stage_folder_for_two_accounts_hardlinks_video_and_skips_receipts(self):
        src = self.root / "incoming" / "clip-one"
        src.mkdir(parents=True)
        (src / "video.mp4").write_bytes(b"x" * 1000)
        (src / "metadata.json").write_text("{}", encoding="utf-8")
        (src / "uploaded.json").write_text("{}", encoding="utf-8")
        targets = [self.settings.resolve("instagram:travel"), self.settings.resolve("instagram:cooking")]
        staged = library.stage(self.settings, src, targets)
        self.assertEqual([s.account.key for s in staged], ["instagram:travel", "instagram:cooking"])
        for s in staged:
            self.assertEqual(sorted(p.name for p in s.path.iterdir()), ["metadata.json", "video.mp4"])
        self.assertEqual(os.stat(src / "video.mp4").st_nlink, 3)   # same file, three names

    def test_stage_video_file_and_copy_mode(self):
        f = self.root / "My Clip!.mp4"
        f.write_bytes(b"x" * 10)
        [s] = library.stage(self.settings, f, [self.settings.resolve("youtube:cooking")], copy=True)
        self.assertEqual(s.name, "my-clip")
        self.assertEqual(os.stat(f).st_nlink, 1)

    def test_stage_video_file_brings_its_cover_only_when_alone_in_its_folder(self):
        yt = self.root / "media" / "youtube" / "cooking" / "uploaded" / "part-04"
        yt.mkdir(parents=True)
        (yt / "Part_04.mp4").write_bytes(b"x" * 10)
        (yt / "thumbnail.jpg").write_bytes(b"jpg")
        (yt / "description.txt").write_text("d", encoding="utf-8")
        [s] = library.stage(self.settings, yt / "Part_04.mp4", [self.settings.resolve("instagram:cooking")],
                            name="part-04-reel", as_type="reel")
        self.assertEqual(sorted(p.name for p in s.path.iterdir()), ["Part_04.mp4", "metadata.json", "thumbnail.jpg"])

        shared = self.root / "downloads"
        shared.mkdir()
        for n in ("a.mp4", "b.mp4", "thumbnail.jpg"):
            (shared / n).write_bytes(b"x")
        [s] = library.stage(self.settings, shared / "a.mp4", [self.settings.resolve("instagram:cooking")])
        self.assertEqual(sorted(p.name for p in s.path.iterdir()), ["a.mp4"])

    def test_stage_rejects_other_files(self):
        f = self.root / "notes.txt"
        f.write_text("x")
        with self.assertRaises(ConfigError):
            library.stage(self.settings, f, [self.settings.resolve("youtube:cooking")])
        self.assertEqual(library.items(self.settings, self.settings.resolve("youtube:cooking")), [])

    def test_item_for_path_and_receipt_formats(self):
        d = self.make_item("instagram:travel", "post", status="uploaded")
        item = library.item_for_path(self.settings, d)
        self.assertEqual((item.account.key, item.status), ("instagram:travel", "uploaded"))
        self.assertIsNone(library.item_for_path(self.settings, self.root))
        (d / "instagram.json").write_text(json.dumps({"travel_ig": {"url": "https://x/1"}}))  # early format
        self.assertEqual(item.url, "https://x/1")
        (d / "instagram.json").write_text(json.dumps({"url": "https://x/2", "media_id": "1"}))
        self.assertEqual(item.url, "https://x/2")


if __name__ == "__main__":
    unittest.main()
