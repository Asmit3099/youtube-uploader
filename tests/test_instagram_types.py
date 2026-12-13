"""Photo posts, carousels and stories, with photo hosting on a fake R2 and a fake Instagram API."""

import io
import json
import unittest
from datetime import datetime, timezone
from unittest import mock

from helpers import FakeGraph, FakeR2, ProjectCase, make_image

from social_uploader import library, service, storage
from social_uploader.config import ConfigError
from social_uploader.media import feed_geometry, image_size, prepare_image
from social_uploader.platforms import instagram
from social_uploader.platforms.base import ConsoleReporter


class SigV4Test(unittest.TestCase):
    def test_matches_aws_published_example(self):
        # "Example: GET Object" from the AWS Signature Version 4 documentation for S3
        h = storage.sign_v4("GET", "https://examplebucket.s3.amazonaws.com/test.txt", {"Range": "bytes=0-9"},
                            storage.EMPTY_SHA256, "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                            "us-east-1", "s3", datetime(2013, 5, 24, tzinfo=timezone.utc))
        self.assertTrue(h["authorization"].endswith(
            "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"))
        self.assertNotIn("host", h)


class GeometryTest(unittest.TestCase):
    def test_feed_shapes_stay_in_range(self):
        for w in range(300, 4001, 137):
            for h in range(300, 4001, 211):
                for fit in ("pad", "crop"):
                    op, W, H, tw, th = feed_geometry(w, h, fit)
                    self.assertTrue(0.8 <= tw / th <= 1.91, (w, h, fit, tw, th))
                    self.assertLessEqual(tw, 1440)
                    self.assertEqual((tw % 2, th % 2), (0, 0))

    def test_tall_ai_image_is_padded_or_cropped(self):
        self.assertEqual(feed_geometry(1024, 1536, "pad")[0], "pad")
        self.assertEqual(feed_geometry(1024, 1536, "crop")[:3], ("crop", 1024, 1280))
        self.assertIsNone(feed_geometry(1080, 1080)[0])


class MediaCase(ProjectCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.r2 = FakeGraph(), FakeR2()
        cls.env_extra = cls.graph.env() + cls.r2.env()

    @classmethod
    def tearDownClass(cls):
        cls.graph.close()
        cls.r2.close()

    def setUp(self):
        super().setUp()
        instagram._discovered.clear()
        g = self.graph
        for lst in (g.posts, g.creates, g.uploads, g.fetched):
            lst.clear()
        g.limit_for.clear()
        g.fail_status_for.clear()
        self.r2.objects.clear(); self.r2.puts.clear(); self.r2.deletes.clear()
        self.r2.fail_puts = False
        p = mock.patch.object(instagram.time, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def item(self, name, files, meta=None, caption=None, target="instagram:rhea"):
        d = self.settings.queue_dir(self.settings.resolve(target), "pending") / name
        d.mkdir(parents=True)
        for fname, spec in files.items():
            if isinstance(spec, tuple):
                make_image(d / fname, *spec)
            else:
                (d / fname).write_bytes(spec)
        if meta is not None:
            (d / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
        if caption is not None:
            (d / "instagram_caption.txt").write_text(caption, encoding="utf-8")
        return d

    def upload(self, target="instagram:rhea"):
        out = io.StringIO()
        res = service.upload(self.settings, self.settings.resolve(target), reporter=ConsoleReporter(out))
        return res, out.getvalue()


class TypeDetectionTest(MediaCase):
    def kind(self, d):
        return instagram.load_job(d)["type"]

    def test_inferred_types(self):
        self.assertEqual(self.kind(self.item("v", {"clip.mp4": b"0", "thumbnail.jpg": b"0"})), "reel")
        self.assertEqual(self.kind(self.item("p", {"photo.jpg": b"0"})), "post")
        self.assertEqual(self.kind(self.item("c", {"01.jpg": b"0", "02.mp4": b"0"})), "carousel")
        self.assertEqual(self.kind(self.item("old", {"reel.mp4": b"0", "source.png": b"0"})), "reel")
        self.assertEqual(self.kind(self.item("s", {"a.jpg": b"0"}, {"instagram": {"type": "story"}})), "story")
        self.assertEqual(self.kind(self.item("vp", {"a.mp4": b"0"}, {"instagram": {"type": "post"}})), "reel")

    def test_invalid_combinations(self):
        cases = [({"a.jpg": b"0", "b.jpg": b"0"}, {"instagram": {"type": "post"}}, "one file"),
                 ({"a.jpg": b"0"}, {"instagram": {"type": "reel"}}, "needs a .mp4"),
                 ({f"{i:02d}.jpg": b"0" for i in range(21)}, None, "2 to 20"),
                 ({"a.jpg": b"0"}, {"instagram": {"type": "carousel"}}, "2 to 20"),
                 ({"a.jpg": b"0"}, {"instagram": {"type": "album"}}, "must be one of"),
                 ({"a.mkv": b"0"}, None, ".mp4 or .mov")]
        for n, (files, meta, msg) in enumerate(cases):
            with self.assertRaises(ValueError, msg=msg) as e:
                instagram.load_job(self.item(f"bad{n}", files, meta))
            self.assertIn(msg, str(e.exception))

    def test_story_has_no_caption_and_check_says_so(self):
        d = self.item("s", {"a.mp4": b"0"}, {"instagram": {"type": "story"}}, caption="ignored")
        self.assertEqual(instagram.load_job(d)["caption"], "")
        self.assertIn("stories have no caption", service.check(self.settings, library.find(
            self.settings, self.settings.resolve("instagram:rhea"), "s")))

    def test_missing_hosting_is_reported_before_connecting(self):
        (self.root / ".env").write_text((self.root / ".env").read_text().replace("R2_BUCKET=bucket\n", ""))
        from social_uploader.config import load_settings
        self.settings = load_settings(root=self.root)
        self.item("p", {"photo.png": (1080, 1080)}, caption="x")
        res, out = self.upload()
        self.assertIn("R2_BUCKET", res[0].error)
        self.assertEqual(self.graph.creates, [])


class ImageTest(MediaCase):
    def test_prepare_tall_png_for_feed_and_story(self):
        src = make_image(self.root / "ai.png", 1024, 1536)
        feed = prepare_image(src, self.root / "feed.jpg", "feed")
        w, h = image_size(feed)
        self.assertTrue(0.8 <= w / h <= 1.91)
        self.assertEqual(feed.read_bytes()[:3], b"\xff\xd8\xff")
        story = prepare_image(make_image(self.root / "big.png", 2160, 3840), self.root / "story.jpg", "story")
        self.assertEqual(image_size(story), (1080, 1920))


class PublishTest(MediaCase):
    def test_photo_post_is_hosted_fetched_published_and_removed(self):
        self.item("photo", {"ai.png": (1024, 1536)}, {"instagram": {"alt_text": "A red square",
                                                                    "collaborators": ["friend"]}}, caption="Hi #red")
        res, out = self.upload()
        self.assertTrue(res[0].url, out)
        [create] = self.graph.creates
        self.assertTrue(create["image_url"].startswith(self.r2.base + "/public/ig-temp/"))
        self.assertEqual((create["caption"], create["alt_text"]), ("Hi #red", "A red square"))
        self.assertNotIn("media_type", create)
        self.assertTrue(self.graph.fetched[0]["jpeg"])
        self.assertEqual(self.r2.objects, {})                       # temporary link removed
        self.assertEqual(self.r2.deletes, self.r2.puts)
        [done] = library.items(self.settings, self.settings.resolve("instagram:rhea"), "uploaded")
        self.assertEqual(done.receipt["type"], "post")

    def test_mixed_carousel(self):
        self.item("trip", {"01-a.jpg": (1080, 1350), "02-b.mp4": b"\0" * 2048, "03-c.png": (1080, 1080, "blue")},
                  caption="Trip")
        res, out = self.upload()
        self.assertTrue(res[0].url, out)
        c1, c2, c3, parent = self.graph.creates
        self.assertEqual((c1["is_carousel_item"], "caption" in c1), ("true", False))
        self.assertEqual((c2["media_type"], c2["upload_type"], c2["is_carousel_item"]), ("VIDEO", "resumable", "true"))
        self.assertEqual(self.graph.uploads[0]["bytes"], 2048)
        self.assertEqual(parent["media_type"], "CAROUSEL")
        self.assertEqual(parent["children"], "CONT_1_R1,CONT_2_R1,CONT_3_R1")
        self.assertEqual(parent["caption"], "Trip")
        self.assertEqual(len(self.graph.fetched), 2)
        self.assertEqual(self.r2.objects, {})

    def test_video_and_photo_stories(self):
        self.item("s1", {"a.mp4": b"\0" * 100}, {"instagram": {"type": "story"}}, caption="ignored")
        self.item("s2", {"b.jpg": (1080, 1920)}, {"instagram": {"type": "story"}})
        res, out = self.upload()
        self.assertEqual([bool(r.url) for r in res], [True, True], out)
        v, p = self.graph.creates
        self.assertEqual((v["media_type"], v["upload_type"], "caption" in v), ("STORIES", "resumable", False))
        self.assertEqual(p["media_type"], "STORIES")
        self.assertIn("image_url", p)

    def test_hosted_photos_removed_even_when_publishing_fails(self):
        self.graph.limit_for.add("R1")
        self.item("p", {"a.jpg": (1080, 1080)}, caption="x")
        res, out = self.upload()
        self.assertIn("limit", res[0].error.lower())
        self.assertEqual(self.r2.objects, {})
        self.assertEqual(len(library.items(self.settings, self.settings.resolve("instagram:rhea"), "pending")), 1)

    def test_hosting_failure_is_reported(self):
        self.r2.fail_puts = True
        self.item("p", {"a.jpg": (1080, 1080)}, caption="x")
        res, _ = self.upload()
        self.assertIn("Photo hosting", res[0].error)
        self.assertEqual(self.graph.creates, [])

    def test_r2_self_test(self):
        self.assertIn("works", storage.status(self.settings, online=True))
        self.assertEqual(self.r2.objects, {})

    def test_r2_wrong_key_is_explained(self):
        env = self.root / ".env"
        env.write_text(env.read_text().replace(f"R2_ACCESS_KEY_ID={FakeR2.ACCESS_KEY}", "R2_ACCESS_KEY_ID=WRONG"))
        from social_uploader.config import load_settings
        self.assertIn("SignatureDoesNotMatch", storage.status(load_settings(root=self.root), online=True))


class StageTest(MediaCase):
    def test_photo_defaults_to_post_and_can_be_story_or_reel(self):
        src = make_image(self.root / "Pic.png", 1080, 1080)
        rhea, coach = self.settings.resolve("instagram:rhea"), self.settings.resolve("instagram:coach")
        [p] = library.stage(self.settings, src, [rhea])
        self.assertEqual(instagram.load_job(p.path)["type"], "post")
        [s] = library.stage(self.settings, src, [coach], as_type="story")
        self.assertEqual(instagram.load_job(s.path)["type"], "story")
        [r] = library.stage(self.settings, src, [rhea], as_type="reel", name="as-reel")
        self.assertTrue((r.path / "reel.mp4").exists())
        self.assertEqual(instagram.load_job(r.path)["type"], "reel")

    def test_several_files_become_a_numbered_carousel(self):
        a = make_image(self.root / "z-last.jpg", 1080, 1080)
        b = self.root / "clip.mp4"
        b.write_bytes(b"0")
        [c] = library.stage(self.settings, [a, b], [self.settings.resolve("instagram:rhea")], name="mix")
        self.assertEqual([f.name for f in instagram.media_files(c.path)], ["01-z-last.jpg", "02-clip.mp4"])
        self.assertEqual(instagram.load_job(c.path)["type"], "carousel")

    def test_carousel_rules(self):
        a = make_image(self.root / "a.jpg", 100, 100)
        with self.assertRaises(ConfigError):
            library.stage(self.settings, [a, a], [self.settings.resolve("youtube:coach")])
        with self.assertRaises(ConfigError):
            library.stage(self.settings, [a, a], [self.settings.resolve("instagram:rhea")], as_type="story")
        with self.assertRaises(ConfigError):
            library.stage(self.settings, a, [self.settings.resolve("instagram:rhea")], as_type="carousel")


if __name__ == "__main__":
    unittest.main()
