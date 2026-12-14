import io
import json
import unittest
from unittest import mock

from helpers import ProjectCase

from social_uploader import library, service
from social_uploader.platforms import youtube
from social_uploader.platforms.base import ConsoleReporter, UploadError


class JobTest(ProjectCase):
    def test_schedule_forces_private_and_converts_to_utc(self):
        d = self.make_item("youtube:coach", "v", {"title": "T", "privacy": "public", "category": "education",
                                                  "publish_at": "2026-12-22T20:00:00+05:30"})
        body = youtube.load_job(d)["body"]
        self.assertEqual(body["status"]["privacyStatus"], "private")
        self.assertEqual(body["status"]["publishAt"], "2026-12-22T14:30:00.000Z")
        self.assertEqual(body["snippet"]["categoryId"], "27")

    def test_validation(self):
        for meta in ({"title": "x" * 101}, {"title": "a <b>"}, {"title": "t", "publish_at": "2026-12-22T20:00:00"}):
            d = self.make_item("youtube:coach", f"bad{len(str(meta))}", meta)
            with self.assertRaises(ValueError, msg=meta):
                youtube.load_job(d)

    def test_instagram_cover_is_never_the_youtube_thumbnail(self):
        d = self.make_item("youtube:coach", "c", {"title": "T"})
        (d / "cover.jpg").write_bytes(b"0")
        self.assertIsNone(youtube.load_job(d)["thumbnail"])
        (d / "thumbnail.jpg").write_bytes(b"0")
        self.assertEqual(youtube.load_job(d)["thumbnail"].name, "thumbnail.jpg")

    def test_not_logged_in_is_explained(self):
        acc = self.settings.resolve("youtube:second")
        self.assertIn("uploader login youtube:second", youtube.status(self.settings, acc))


class UploadFlowTest(ProjectCase):
    """Service-level flow with the YouTube API replaced by a fake."""

    def setUp(self):
        super().setUp()
        self.uploaded = []

        def fake_upload(yt, item, reporter, now=False):
            if item.name == "limit":
                raise UploadError("uploadLimitExceeded", limit_reached=True)
            self.uploaded.append((yt, item.account.key, item.name))
            r = {"video_id": item.name, "url": f"https://youtu.be/{item.name}"}
            item.receipt_path.write_text(json.dumps(r))
            return r

        for name, fn in (("connect", lambda s, a, interactive=False: f"client:{a.name}"), ("upload", fake_upload)):
            p = mock.patch.object(youtube, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def test_each_account_uses_its_own_client_and_queue(self):
        self.make_item("youtube:coach", "c1")
        self.make_item("youtube:second", "s1")
        for target in ("youtube:coach", "youtube:second"):
            service.upload(self.settings, self.settings.resolve(target), reporter=ConsoleReporter(io.StringIO()))
        self.assertEqual(self.uploaded, [("client:coach", "youtube:coach", "c1"), ("client:second", "youtube:second", "s1")])
        for target, name in (("youtube:coach", "c1"), ("youtube:second", "s1")):
            [i] = library.items(self.settings, self.settings.resolve(target), "uploaded")
            self.assertEqual((i.name, i.url), (name, f"https://youtu.be/{name}"))

    def test_daily_limit_stops_and_keeps_rest_pending(self):
        for n in ("a1", "limit", "z9"):
            self.make_item("youtube:coach", n)
        out = io.StringIO()
        results = service.upload(self.settings, self.settings.resolve("youtube:coach"), reporter=ConsoleReporter(out))
        self.assertEqual([r.item for r in results], ["a1", "limit"])
        pending = [i.name for i in library.items(self.settings, self.settings.resolve("youtube:coach"), "pending")]
        self.assertEqual(pending, ["limit", "z9"])
        lines = self.settings.upload_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual([ln.split(" | ", 1)[1] for ln in lines], [
            "YouTube   | Coach TV (youtube:coach) | UPLOADED | a1 | https://youtu.be/a1",
            "YouTube   | Coach TV (youtube:coach) | FAILED | limit | uploadLimitExceeded",
        ])

    def test_external_folder_is_uploaded_but_not_moved(self):
        d = self.root / "elsewhere" / "vid"
        d.mkdir(parents=True)
        (d / "v.mp4").write_bytes(b"0")
        service.upload_paths(self.settings, self.settings.resolve("youtube"), [d], reporter=ConsoleReporter(io.StringIO()))
        self.assertTrue((d / "uploaded.json").exists())


if __name__ == "__main__":
    unittest.main()
