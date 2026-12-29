import io
import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from helpers import IGLOGIN, UNIFIED, FakeGraph, ProjectCase

from social_uploader import library, service
from social_uploader.config import ConfigError
from social_uploader.platforms import instagram
from social_uploader.platforms.base import ConsoleReporter


class InstagramCase(ProjectCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = FakeGraph()
        cls.env_extra = cls.fake.env()

    @classmethod
    def tearDownClass(cls):
        cls.fake.close()

    def setUp(self):
        super().setUp()
        instagram._discovered.clear()
        f = self.fake
        f.posts.clear(); f.creates.clear(); f.uploads.clear(); f.limit_for.clear(); f.fail_status_for.clear()
        f.transient_create = 0
        f.fail_uploads = 0
        p = mock.patch.object(instagram.time, "sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)

    def run_upload(self, target, names=None, **kw):
        out = io.StringIO()
        acc = self.settings.resolve(target)
        results = service.upload(self.settings, acc, names, reporter=ConsoleReporter(out), **kw)
        return results, out.getvalue()


class AccountsTest(InstagramCase):
    def test_unified_token_reaches_two_accounts_over_pages(self):
        mode, accs = instagram.discover(self.settings, UNIFIED)
        self.assertEqual(mode, "unified")
        self.assertEqual([a["username"] for a in accs], ["travel_ig", "cooking_ig"])

    def test_connect_by_configured_username(self):
        ctx = instagram.connect(self.settings, self.settings.resolve("instagram:cooking"))
        self.assertEqual((ctx["id"], ctx["api"]), ("C1", self.fake.base + "/fb/v27.0"))
        solo = instagram.connect(self.settings, self.settings.resolve("instagram:solo"))
        self.assertEqual((solo["id"], solo["mode"]), ("999", "instagram"))

    def test_unreachable_username_is_explained(self):
        cfg = self.root / "config" / "accounts.toml"
        cfg.write_text(cfg.read_text().replace('username = "cooking_ig"', 'username = "someone_else"'))
        from social_uploader.config import load_settings
        s = load_settings(root=self.root)
        with self.assertRaises(ConfigError) as e:
            instagram.connect(s, s.resolve("instagram:cooking"))
        self.assertIn("@travel_ig", str(e.exception))

    def test_status_online_shows_quota(self):
        st = instagram.status(self.settings, self.settings.resolve("instagram:travel"), online=True)
        self.assertIn("3 of 100", st)

    def test_instagram_login_token_is_renewed_and_kept_in_secrets(self):
        state_file = self.settings.secrets_dir / "instagram" / "token_state.json"
        instagram.token_for(self.settings, "INSTAGRAM_TOKEN_SOLO")
        state = json.loads(state_file.read_text())
        state["INSTAGRAM_TOKEN_SOLO"]["refreshed_at"] = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        state_file.write_text(json.dumps(state))
        self.assertEqual(instagram.token_for(self.settings, "INSTAGRAM_TOKEN_SOLO"), IGLOGIN + "-renewed")


class UploadTest(InstagramCase):
    def test_posts_to_the_right_account_and_moves_to_uploaded(self):
        self.make_item("instagram:cooking", "reel-1", {"contains_synthetic_media": True,
                                                     "instagram": {"thumb_offset_ms": 1200}}, caption="Hello #cooking")
        results, out = self.run_upload("instagram:cooking")
        self.assertEqual(self.fake.posts, [("/fb", "C1")])
        create = self.fake.creates[0]
        self.assertEqual((create["caption"], create["thumb_offset"], create["is_ai_generated"]),
                         ("Hello #cooking", "1200", "true"))
        self.assertEqual(self.fake.uploads[0]["bytes"], 4096)
        self.assertEqual(self.fake.uploads[0]["auth"], f"OAuth {UNIFIED}")
        acc = self.settings.resolve("instagram:cooking")
        [done] = library.items(self.settings, acc, "uploaded")
        self.assertEqual(done.receipt["username"], "cooking_ig")
        self.assertEqual(results[0].url, done.url)
        self.assertEqual(library.items(self.settings, acc, "pending"), [])
        self.assertNotIn("SECRET", out)
        [line] = self.settings.upload_log.read_text(encoding="utf-8").splitlines()
        self.assertRegex(line, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \| Instagram +\| @cooking_ig \(instagram:cooking\) "
                               r"\| POSTED \| reel-1 \(reel\) \| " + re.escape(done.url) + "$")

    def test_youtube_text_is_cleaned_when_no_caption(self):
        d = self.make_item("instagram:travel", "r", {"title": "t"})
        (d / "description.txt").write_text("Line #shorts\n\n\n\nMore", encoding="utf-8")
        self.run_upload("instagram:travel")
        self.assertEqual(self.fake.creates[0]["caption"], "Line\n\nMore")

    def test_not_due_is_skipped_unless_now(self):
        self.make_item("instagram:travel", "later", {"publish_at": "2099-01-01T00:00:00+00:00"}, caption="x")
        results, out = self.run_upload("instagram:travel")
        self.assertEqual((results[0].skipped, self.fake.posts), ("not due yet", []))
        results, _ = self.run_upload("instagram:travel", now=True)
        self.assertTrue(results[0].url)

    def test_limit_stops_the_account_and_keeps_items_pending(self):
        self.fake.limit_for.add("R1")
        for n in ("a", "b"):
            self.make_item("instagram:travel", n, caption=n)
        results, out = self.run_upload("instagram:travel")
        self.assertEqual(len(results), 1)
        self.assertIn("Daily limit reached", out)
        self.assertEqual(len(library.items(self.settings, self.settings.resolve("instagram:travel"), "pending")), 2)

    def test_processing_error_keeps_item_pending(self):
        self.fake.fail_status_for.add("R1")
        self.make_item("instagram:travel", "bad", caption="x")
        results, _ = self.run_upload("instagram:travel")
        self.assertIn("2207026", results[0].error)
        self.assertEqual(len(library.items(self.settings, self.settings.resolve("instagram:travel"), "pending")), 1)

    def test_transient_error_is_retried(self):
        self.fake.transient_create = 1
        self.make_item("instagram:travel", "retry", caption="x")
        results, out = self.run_upload("instagram:travel")
        self.assertTrue(results[0].url)
        self.assertIn("retrying", out)

    def test_rejected_upload_retries_with_a_fresh_container(self):
        self.fake.fail_uploads = 1
        self.make_item("instagram:travel", "flaky", caption="x")
        results, out = self.run_upload("instagram:travel")
        self.assertTrue(results[0].url, out)
        self.assertIn("starting a fresh upload", out)
        self.assertEqual(len(self.fake.creates), 2)          # second container used
        self.assertEqual(len(self.fake.uploads), 1)

    def test_upload_gives_up_after_three_rejections(self):
        self.fake.fail_uploads = 3
        self.make_item("instagram:travel", "broken", caption="x")
        results, _ = self.run_upload("instagram:travel")
        self.assertIn("Request processing failed", results[0].error)
        self.assertEqual((len(self.fake.creates), self.fake.posts), (3, []))

    def test_receipt_in_pending_is_skipped_and_moved(self):
        d = self.make_item("instagram:travel", "already", caption="x")
        (d / "instagram.json").write_text(json.dumps({"url": "https://x"}))
        results, _ = self.run_upload("instagram:travel")
        self.assertEqual((results[0].skipped, self.fake.posts), ("already uploaded", []))
        self.assertEqual(len(library.items(self.settings, self.settings.resolve("instagram:travel"), "uploaded")), 1)

    def test_invalid_item_is_reported_without_connecting(self):
        d = self.make_item("instagram:travel", "mkv", video="v.mkv", caption="x")
        self.assertTrue(d.exists())
        results, _ = self.run_upload("instagram:travel")
        self.assertIn(".mp4 or .mov", results[0].error)
        self.assertEqual(self.fake.creates, [])

    def test_caption_limits(self):
        d = self.make_item("instagram:travel", "tags", caption=" ".join(f"#t{i}" for i in range(31)))
        with self.assertRaises(ValueError):
            instagram.load_job(d)
        (d / "instagram_caption.txt").write_text("x" * 2201)
        with self.assertRaises(ValueError):
            instagram.load_job(d)

    def test_network_error_never_shows_token(self):
        with self.assertRaises(instagram.ApiError) as e:
            instagram._call("GET", "http://127.0.0.1:1/x", params={"access_token": "LEAKME"})
        self.assertNotIn("LEAKME", str(e.exception))


if __name__ == "__main__":
    unittest.main()
