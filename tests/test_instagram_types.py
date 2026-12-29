"""Photo posts, carousels and stories, with photo hosting on a fake Google Drive and a fake Instagram API."""

import io
import json
import unittest
from unittest import mock

from helpers import FakeDrive, FakeDriveError, FakeGraph, ProjectCase, make_image

from social_uploader import library, service, storage
from social_uploader.config import ConfigError
from social_uploader.media import feed_geometry, image_size, prepare_cover, prepare_image
from social_uploader.platforms import instagram
from social_uploader.platforms.base import ConsoleReporter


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
        cls.graph = FakeGraph()
        cls.env_extra = cls.graph.env()

    @classmethod
    def tearDownClass(cls):
        cls.graph.close()

    def setUp(self):
        super().setUp()
        instagram._discovered.clear()
        g = self.graph
        for lst in (g.posts, g.creates, g.uploads, g.fetched):
            lst.clear()
        g.limit_for.clear()
        g.fail_status_for.clear()
        self.drive = FakeDrive()
        self.addCleanup(self.drive.close)
        env = self.root / ".env"
        env.write_text(env.read_text() + self.drive.env())
        from social_uploader.config import load_settings
        self.settings = load_settings(root=self.root)
        token = storage.token_file(self.settings)          # "logged in"
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_text("{}")
        for target, value in ((instagram.time, "sleep"), (storage, "_drive_service")):
            p = mock.patch.object(target, value, (lambda s: None) if value == "sleep"
                                  else (lambda settings, interactive=False: self.drive.service()))
            p.start()
            self.addCleanup(p.stop)

    def item(self, name, files, meta=None, caption=None, target="instagram:travel"):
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

    def upload(self, target="instagram:travel"):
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
            self.settings, self.settings.resolve("instagram:travel"), "s")))

    def test_missing_hosting_is_reported_before_connecting(self):
        storage.token_file(self.settings).unlink()
        self.item("p", {"photo.png": (1080, 1080)}, caption="x")
        res, out = self.upload()
        self.assertIn("login drive", res[0].error)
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
    def test_photo_post_is_shared_fetched_published_and_deleted(self):
        self.item("photo", {"ai.png": (1024, 1536)}, {"instagram": {"alt_text": "A red square",
                                                                    "collaborators": ["friend"]}}, caption="Hi #red")
        res, out = self.upload()
        self.assertTrue(res[0].url, out)
        [create] = self.graph.creates
        self.assertTrue(create["image_url"].startswith(self.drive.base + "/dl?id=F"))
        self.assertEqual((create["caption"], create["alt_text"]), ("Hi #red", "A red square"))
        self.assertNotIn("media_type", create)
        self.assertTrue(self.graph.fetched[0]["jpeg"])
        self.assertEqual(self.drive.photos(), {})                   # temporary file deleted
        self.assertEqual(self.drive.deleted, self.drive.uploads)
        [folder] = self.drive.files.values()
        self.assertEqual(folder["name"], storage.DEFAULT_FOLDER)
        [done] = library.items(self.settings, self.settings.resolve("instagram:travel"), "uploaded")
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
        self.assertEqual(self.drive.photos(), {})

    def test_folder_is_created_once_and_reused(self):
        for n in ("a", "b"):
            self.item(n, {"x.jpg": (1080, 1080)}, caption=n)
        res, _ = self.upload()
        self.assertTrue(all(r.url for r in res))
        self.assertEqual(sum(1 for f in self.drive.files.values() if f.get("folder")), 1)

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
        self.assertEqual(self.drive.photos(), {})
        self.assertEqual(len(library.items(self.settings, self.settings.resolve("instagram:travel"), "pending")), 1)

    def test_drive_api_not_enabled_is_explained(self):
        self.drive.fail_create = FakeDriveError(403, "Forbidden", b'{"error": {"errors": [{"reason": "accessNotConfigured"}]}}')
        self.item("p", {"a.jpg": (1080, 1080)}, caption="x")
        res, _ = self.upload()
        self.assertIn("Photo hosting (Google Drive)", res[0].error)
        self.assertIn("drive.googleapis.com", res[0].error)
        self.assertEqual(self.graph.creates, [])

    def test_other_drive_errors_are_short(self):
        self.drive.fail_create = FakeDriveError(500, "Backend Error")
        self.item("p", {"a.jpg": (1080, 1080)}, caption="x")
        res, _ = self.upload()
        self.assertIn("Google Drive error 500: Backend Error", res[0].error)

    def test_drive_self_test(self):
        st = storage.status(self.settings, online=True)
        self.assertIn(f"Drive of {FakeDrive.EMAIL} works", st)
        self.assertEqual(self.drive.photos(), {})

    def test_drive_self_test_detects_non_public_link(self):
        env = self.root / ".env"
        env.write_text(env.read_text().replace("/dl?id={id}", "/dl?id=nothing-{id}"))
        from social_uploader.config import load_settings
        st = storage.status(load_settings(root=self.root), online=True)
        self.assertIn("returned 404 (text/html)", st)
        self.assertEqual(self.drive.photos(), {})

    def test_status_offline(self):
        self.assertEqual(storage.status(self.settings), "logged in")
        storage.token_file(self.settings).unlink()
        self.assertIn("login drive", storage.status(self.settings))


class StageTest(MediaCase):
    def test_photo_defaults_to_post_and_can_be_story_or_reel(self):
        src = make_image(self.root / "Pic.png", 1080, 1080)
        travel, cooking = self.settings.resolve("instagram:travel"), self.settings.resolve("instagram:cooking")
        [p] = library.stage(self.settings, src, [travel])
        self.assertEqual(instagram.load_job(p.path)["type"], "post")
        [s] = library.stage(self.settings, src, [cooking], as_type="story")
        self.assertEqual(instagram.load_job(s.path)["type"], "story")
        [r] = library.stage(self.settings, src, [travel], as_type="reel", name="as-reel")
        self.assertTrue((r.path / "reel.mp4").exists())
        self.assertEqual(instagram.load_job(r.path)["type"], "reel")

    def test_several_files_become_a_numbered_carousel(self):
        a = make_image(self.root / "z-last.jpg", 1080, 1080)
        b = self.root / "clip.mp4"
        b.write_bytes(b"0")
        [c] = library.stage(self.settings, [a, b], [self.settings.resolve("instagram:travel")], name="mix")
        self.assertEqual([f.name for f in instagram.media_files(c.path)], ["01-z-last.jpg", "02-clip.mp4"])
        self.assertEqual(instagram.load_job(c.path)["type"], "carousel")

    def test_carousel_rules(self):
        a = make_image(self.root / "a.jpg", 100, 100)
        with self.assertRaises(ConfigError):
            library.stage(self.settings, [a, a], [self.settings.resolve("youtube:cooking")])
        with self.assertRaises(ConfigError):
            library.stage(self.settings, [a, a], [self.settings.resolve("instagram:travel")], as_type="story")
        with self.assertRaises(ConfigError):
            library.stage(self.settings, a, [self.settings.resolve("instagram:travel")], as_type="carousel")



class CoverTest(MediaCase):
    def test_cover_choice(self):
        d = self.item("both", {"v.mp4": b"0", "thumbnail.jpg": b"0", "cover.png": b"0"})
        self.assertEqual(instagram.load_job(d)["cover"].name, "cover.png")          # vertical cover wins
        d = self.item("thumb", {"v.mp4": b"0", "thumbnail.jpg": b"0"})
        self.assertEqual(instagram.load_job(d)["cover"].name, "thumbnail.jpg")
        d = self.item("none", {"v.mp4": b"0", "thumbnail.jpg": b"0"}, {"instagram": {"cover": False}})
        self.assertIsNone(instagram.load_job(d)["cover"])
        d = self.item("named", {"v.mp4": b"0", "art.jpg": b"0"}, {"instagram": {"type": "reel", "cover": "art.jpg"}})
        self.assertEqual(instagram.load_job(d)["cover"].name, "art.jpg")
        d = self.item("frame", {"v.mp4": b"0", "thumbnail.jpg": b"0"}, {"instagram": {"thumb_offset_ms": 500}})
        j = instagram.load_job(d)
        self.assertEqual((j["cover"], j["params"]["thumb_offset"]), (None, "500"))   # explicit frame wins
        d = self.item("story", {"v.mp4": b"0", "thumbnail.jpg": b"0"}, {"instagram": {"type": "story"}})
        self.assertIsNone(instagram.load_job(d)["cover"])                            # stories have no cover
        with self.assertRaises(ValueError):
            instagram.load_job(self.item("bad", {"v.mp4": b"0"}, {"instagram": {"cover": "nope.jpg"}}))

    def test_prepare_cover_shapes(self):
        wide = make_image(self.root / "yt.jpg", 1280, 720)
        for fit in ("blur", "crop"):
            out = prepare_cover(wide, self.root / f"c-{fit}.jpg", fit)
            self.assertEqual(image_size(out), (1080, 1920))
            self.assertEqual(out.read_bytes()[:3], b"\xff\xd8\xff")
        tall = prepare_cover(make_image(self.root / "t.png", 720, 1280), self.root / "t.jpg")
        self.assertEqual(image_size(tall), (1080, 1920))

    def test_reel_uses_thumbnail_as_cover_via_drive(self):
        self.item("r", {"clip.mp4": b"\0" * 500, "thumbnail.jpg": (1280, 720)}, caption="Hi")
        res, out = self.upload()
        self.assertTrue(res[0].url, out)
        [create] = self.graph.creates
        self.assertEqual(create["media_type"], "REELS")
        self.assertTrue(create["cover_url"].startswith(self.drive.base + "/dl?id="))
        self.assertNotIn("thumb_offset", create)
        [cover] = self.graph.fetched
        self.assertEqual((cover["field"], cover["jpeg"]), ("cover_url", True))
        self.assertEqual(self.drive.photos(), {})                 # cover deleted from Drive after publishing
        self.assertIn("Cover: thumbnail.jpg", out)

    def test_reel_without_hosting_posts_with_default_frame(self):
        storage.token_file(self.settings).unlink()
        self.item("r", {"clip.mp4": b"\0" * 500, "thumbnail.jpg": (1280, 720)}, caption="Hi")
        check = service.check(self.settings, library.find(self.settings, self.settings.resolve("instagram:travel"), "r"))
        self.assertIn("SKIPPED", check)
        res, out = self.upload()
        self.assertTrue(res[0].url, out)
        self.assertNotIn("cover_url", self.graph.creates[0])
        self.assertIn("skipped", out)

    def expired_drive(self):
        def boom(settings, interactive=False):
            raise ConfigError("The Google Drive login has expired. Run:  uploader.bat login drive")
        p = mock.patch.object(storage, "_drive_service", boom)
        p.start()
        self.addCleanup(p.stop)

    def test_reel_posts_without_cover_when_drive_login_expired(self):
        self.expired_drive()
        self.item("r", {"clip.mp4": b"\0" * 500, "thumbnail.jpg": (1280, 720)}, caption="Hi")
        res, out = self.upload()
        self.assertTrue(res[0].url, out)
        self.assertEqual(self.graph.creates[0]["media_type"], "REELS")
        self.assertNotIn("cover_url", self.graph.creates[0])
        self.assertIn("Cover thumbnail.jpg skipped (Google Drive: The Google Drive login has expired", out)

    def test_reel_posts_without_cover_when_drive_upload_fails(self):
        self.drive.fail_create = FakeDriveError(500, "backendError")
        self.item("r", {"clip.mp4": b"\0" * 500, "thumbnail.jpg": (1280, 720)}, caption="Hi")
        res, out = self.upload()
        self.assertTrue(res[0].url, out)
        self.assertNotIn("cover_url", self.graph.creates[0])
        self.assertEqual(self.drive.photos(), {})

    def test_reel_posts_without_cover_when_thumbnail_is_unreadable(self):
        self.item("r", {"clip.mp4": b"\0" * 500, "thumbnail.jpg": b"not an image"}, caption="Hi")
        res, out = self.upload()
        self.assertTrue(res[0].url, out)
        self.assertNotIn("cover_url", self.graph.creates[0])
        self.assertIn("could not read the image", out)

    def test_photo_post_still_fails_when_drive_login_expired(self):
        self.expired_drive()
        self.item("p", {"pic.jpg": (1080, 1080)}, caption="Hi")
        res, _ = self.upload()
        self.assertIn("Google Drive login has expired", res[0].error)
        self.assertEqual(self.graph.posts, [])

    def test_check_describes_the_cover(self):
        self.item("r", {"clip.mp4": b"0", "thumbnail.jpg": (1280, 720)}, caption="x")
        text = service.check(self.settings, library.find(self.settings, self.settings.resolve("instagram:travel"), "r"))
        self.assertIn("cover:     thumbnail.jpg (1280x720 -> 1080x1920, whole image on a blurred background", text)


if __name__ == "__main__":
    unittest.main()
