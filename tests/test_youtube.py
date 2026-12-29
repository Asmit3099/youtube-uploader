import io
import json
import os
import time
import unittest
from unittest import mock

from helpers import ProjectCase

from social_uploader import library, service
from social_uploader.config import ConfigError
from social_uploader.platforms import youtube
from social_uploader.platforms.base import ConsoleReporter, UploadError


class JobTest(ProjectCase):
    def test_schedule_forces_private_and_converts_to_utc(self):
        d = self.make_item("youtube:cooking", "v", {"title": "T", "privacy": "public", "category": "education",
                                                  "publish_at": "2026-12-22T20:00:00+05:30"})
        body = youtube.load_job(d)["body"]
        self.assertEqual(body["status"]["privacyStatus"], "private")
        self.assertEqual(body["status"]["publishAt"], "2026-12-22T14:30:00.000Z")
        self.assertEqual(body["snippet"]["categoryId"], "27")

    def test_validation(self):
        for meta in ({"title": "x" * 101}, {"title": "a <b>"}, {"title": "t", "publish_at": "2026-12-22T20:00:00"}):
            d = self.make_item("youtube:cooking", f"bad{len(str(meta))}", meta)
            with self.assertRaises(ValueError, msg=meta):
                youtube.load_job(d)

    def test_instagram_cover_is_never_the_youtube_thumbnail(self):
        d = self.make_item("youtube:cooking", "c", {"title": "T"})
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
        self.make_item("youtube:cooking", "c1")
        self.make_item("youtube:second", "s1")
        for target in ("youtube:cooking", "youtube:second"):
            service.upload(self.settings, self.settings.resolve(target), reporter=ConsoleReporter(io.StringIO()))
        self.assertEqual(self.uploaded, [("client:cooking", "youtube:cooking", "c1"), ("client:second", "youtube:second", "s1")])
        for target, name in (("youtube:cooking", "c1"), ("youtube:second", "s1")):
            [i] = library.items(self.settings, self.settings.resolve(target), "uploaded")
            self.assertEqual((i.name, i.url), (name, f"https://youtu.be/{name}"))

    def test_daily_limit_stops_and_keeps_rest_pending(self):
        for n in ("a1", "limit", "z9"):
            self.make_item("youtube:cooking", n)
        out = io.StringIO()
        results = service.upload(self.settings, self.settings.resolve("youtube:cooking"), reporter=ConsoleReporter(out))
        self.assertEqual([r.item for r in results], ["a1", "limit"])
        pending = [i.name for i in library.items(self.settings, self.settings.resolve("youtube:cooking"), "pending")]
        self.assertEqual(pending, ["limit", "z9"])
        lines = self.settings.upload_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual([ln.split(" | ", 1)[1] for ln in lines], [
            "YouTube   | Cooking TV (youtube:cooking) | UPLOADED | a1 | https://youtu.be/a1",
            "YouTube   | Cooking TV (youtube:cooking) | FAILED | limit | uploadLimitExceeded",
        ])

    def test_external_folder_is_uploaded_but_not_moved(self):
        d = self.root / "elsewhere" / "vid"
        d.mkdir(parents=True)
        (d / "v.mp4").write_bytes(b"0")
        service.upload_paths(self.settings, self.settings.resolve("youtube"), [d], reporter=ConsoleReporter(io.StringIO()))
        self.assertTrue((d / "uploaded.json").exists())



class _Call:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


class FakeYouTube:
    """videos().list returns the given processing states in turn; thumbnails().set records when it was called."""

    def __init__(self, states):
        self.states, self.calls = list(states), []

    def videos(self):
        return self

    def thumbnails(self):
        return self

    def list(self, part, id):
        def run():
            st = self.states.pop(0) if len(self.states) > 1 else self.states[0]
            self.calls.append(("list", st))
            return {"items": [{"processingDetails": {"processingStatus": st}, "status": {"uploadStatus": "uploaded"}}]}
        return _Call(run)

    def set(self, videoId, media_body):
        return _Call(lambda: self.calls.append(("set", videoId)) or {})


class ThumbnailTest(ProjectCase):
    def setUp(self):
        super().setUp()
        self.thumb = self.root / "thumbnail.jpg"
        self.thumb.write_bytes(b"\xff\xd8\xff" + b"\0" * 100)
        p = mock.patch.object(youtube.time, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def test_thumbnail_is_set_only_after_processing(self):
        yt = FakeYouTube(["processing", "processing", "succeeded"])
        self.assertTrue(youtube.set_thumbnail(yt, "vid1", self.thumb, ConsoleReporter(io.StringIO())))
        self.assertEqual(yt.calls, [("list", "processing"), ("list", "processing"), ("list", "succeeded"), ("set", "vid1")])

    def test_failed_processing_sets_no_thumbnail(self):
        yt = FakeYouTube(["failed"])
        self.assertFalse(youtube.set_thumbnail(yt, "vid1", self.thumb, ConsoleReporter(io.StringIO())))
        self.assertNotIn(("set", "vid1"), yt.calls)

    def test_timeout_still_sets_it_and_says_how_to_redo(self):
        yt, out = FakeYouTube(["processing"]), io.StringIO()
        with mock.patch.object(youtube, "PROCESSING_TIMEOUT", 0):
            self.assertTrue(youtube.set_thumbnail(yt, "vid1", self.thumb, ConsoleReporter(out)))
        self.assertEqual(yt.calls[-1], ("set", "vid1"))
        self.assertIn("uploader thumbnail", out.getvalue())

    def test_reapply_uses_the_receipt_and_records_the_result(self):
        d = self.make_item("youtube:cooking", "short-1", status="uploaded")
        (d / "thumbnail.jpg").write_bytes(self.thumb.read_bytes())
        (d / "uploaded.json").write_text(json.dumps({"video_id": "abc", "url": "https://youtu.be/abc", "thumbnail": True}))
        yt = FakeYouTube(["succeeded"])
        item = library.find(self.settings, self.settings.resolve("youtube:cooking"), "short-1", status=None)
        with mock.patch.object(youtube, "connect", lambda s, a, interactive=False: yt):
            self.assertTrue(youtube.reapply_thumbnail(self.settings, item, ConsoleReporter(io.StringIO())))
        self.assertEqual(yt.calls[-1], ("set", "abc"))
        self.assertTrue(json.loads((d / "uploaded.json").read_text())["thumbnail"])

    def test_failed_reapply_leaves_the_receipt_alone(self):
        d = self.make_item("youtube:cooking", "short-2", status="uploaded")
        (d / "thumbnail.jpg").write_bytes(self.thumb.read_bytes())
        receipt = {"video_id": "xyz", "url": "https://youtu.be/xyz", "thumbnail": True}
        (d / "uploaded.json").write_text(json.dumps(receipt))
        item = library.find(self.settings, self.settings.resolve("youtube:cooking"), "short-2", status=None)
        with mock.patch.object(youtube, "connect", lambda s, a, interactive=False: FakeYouTube(["failed"])):
            self.assertFalse(youtube.reapply_thumbnail(self.settings, item, ConsoleReporter(io.StringIO())))
        self.assertEqual(json.loads((d / "uploaded.json").read_text()), receipt)



class SafetyTest(ProjectCase):
    """Failures around an upload never lose it, never crash the run, never post twice."""

    def run_with(self, fake_upload, names=None):
        out = io.StringIO()
        with mock.patch.object(youtube, "connect", lambda *a, **k: "yt"), \
                mock.patch.object(youtube, "upload", fake_upload):
            results = service.upload(self.settings, self.settings.resolve("youtube:cooking"), names,
                                     reporter=ConsoleReporter(out))
        return results, out.getvalue()

    def test_error_after_the_upload_keeps_it_as_uploaded(self):
        self.make_item("youtube:cooking", "a1")

        def up(yt, item, reporter, now=False):
            item.receipt_path.write_text(json.dumps({"video_id": "a1", "url": "https://youtu.be/a1"}))
            raise ConnectionError("dropped during the playlist step")

        results, out = self.run_with(up)
        self.assertEqual(results[0].url, "https://youtu.be/a1")
        [done] = library.items(self.settings, self.settings.resolve("youtube:cooking"), "uploaded")
        self.assertEqual(done.name, "a1")
        self.assertIn("is uploaded, but a step after the upload failed", out)
        self.assertIn("UPLOADED | a1", self.settings.upload_log.read_text(encoding="utf-8"))

    def test_unexpected_error_before_the_upload_is_reported_and_stops(self):
        for n in ("a1", "a2"):
            self.make_item("youtube:cooking", n)

        def up(yt, item, reporter, now=False):
            raise ConnectionError("network down")

        results, out = self.run_with(up)
        self.assertEqual([(r.item, r.error) for r in results], [("a1", "ConnectionError: network down")])
        self.assertEqual(len(library.items(self.settings, self.settings.resolve("youtube:cooking"), "pending")), 2)
        self.assertFalse((library.find(self.settings, self.settings.resolve("youtube:cooking"), "a1").path / library.CLAIM).exists())

    def test_item_being_uploaded_elsewhere_is_skipped(self):
        d = self.make_item("youtube:cooking", "a1")
        (d / library.CLAIM).write_text("pid 1")
        results, out = self.run_with(lambda *a, **k: self.fail("must not upload"))
        self.assertIn("being uploaded by another run", results[0].skipped)
        self.assertTrue((d / library.CLAIM).exists())  # the other run's claim is left alone

    def test_stale_claim_is_taken_over_and_removed_after_upload(self):
        d = self.make_item("youtube:cooking", "a1")
        (d / library.CLAIM).write_text("pid 1")
        old = time.time() - library.CLAIM_STALE - 60
        os.utime(d / library.CLAIM, (old, old))

        def up(yt, item, reporter, now=False):
            r = {"video_id": "a1", "url": "https://youtu.be/a1"}
            item.receipt_path.write_text(json.dumps(r))
            return r

        results, _ = self.run_with(up)
        self.assertEqual(results[0].url, "https://youtu.be/a1")
        [done] = library.items(self.settings, self.settings.resolve("youtube:cooking"), "uploaded")
        self.assertFalse((done.path / library.CLAIM).exists())


class FakeResumable:
    def __init__(self, vid):
        self.vid = vid

    def next_chunk(self):
        return None, {"id": self.vid}


class FakeYouTubeUpload(FakeYouTube):
    """Uploads succeed; the playlist step fails with a network error."""

    def __init__(self):
        super().__init__(["succeeded"])

    def insert(self, **kw):
        return FakeResumable("v123")

    def playlists(self):
        raise ConnectionError("dropped")


class UploadReceiptTest(ProjectCase):
    def test_network_error_in_playlist_step_still_saves_the_receipt(self):
        d = self.make_item("youtube:cooking", "p1", {"title": "P1", "playlist": "Series"})
        item = library.find(self.settings, self.settings.resolve("youtube:cooking"), "p1")
        out = io.StringIO()
        r = youtube.upload(FakeYouTubeUpload(), item, ConsoleReporter(out))
        self.assertEqual(r["url"], "https://youtu.be/v123")
        self.assertEqual(json.loads((d / "uploaded.json").read_text())["video_id"], "v123")
        self.assertIn("Playlist step failed", out.getvalue())


class LoginTest(ProjectCase):
    def test_revoked_login_asks_to_log_in_again(self):
        from google.auth.exceptions import RefreshError
        token = self.settings.youtube_token_file(self.settings.resolve("youtube:cooking"))
        token.parent.mkdir(parents=True, exist_ok=True)
        token.write_text("{}")
        creds = mock.Mock(valid=False, expired=True, refresh_token="r")
        creds.refresh.side_effect = RefreshError("invalid_grant: Token has been expired or revoked.")
        with mock.patch("google.oauth2.credentials.Credentials.from_authorized_user_file", return_value=creds):
            with self.assertRaises(ConfigError) as cm:
                youtube.connect(self.settings, self.settings.resolve("youtube:cooking"))
        self.assertIn("uploader login youtube:cooking", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
