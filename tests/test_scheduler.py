import io
from datetime import datetime, timedelta, timezone
from unittest import mock

from test_instagram import InstagramCase

from social_uploader import cli, scheduler
from social_uploader.platforms import instagram
from social_uploader.platforms.base import ConsoleReporter


def at(minutes: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat()


class SchedulerTest(InstagramCase):
    def setUp(self):
        super().setUp()
        # simulated clock: waiting for a publish time takes no real time
        self.clock = {"t": datetime.now(timezone.utc)}
        for target, new in ((instagram, "_now"), (instagram.time, "sleep")):
            fn = (lambda: self.clock["t"]) if new == "_now" else \
                 (lambda s: self.clock.update(t=self.clock["t"] + timedelta(seconds=s)))
            p = mock.patch.object(target, new, fn)
            p.start()
            self.addCleanup(p.stop)

    def run_due(self, dry_run=False):
        out = io.StringIO()
        return scheduler.run_due(self.settings, ConsoleReporter(out), dry_run=dry_run), out.getvalue()

    def test_only_due_items_with_an_instagram_time_are_posted(self):
        self.make_item("instagram:travel", "due", {"instagram": {"publish_at": at(-1)}}, caption="a")
        self.make_item("instagram:travel", "soon", {"instagram": {"publish_at": at(5)}}, caption="b")   # within 10 min
        self.make_item("instagram:travel", "later", {"instagram": {"publish_at": at(60)}}, caption="c")
        self.make_item("instagram:travel", "no-time", caption="d")                       # manual only
        self.make_item("instagram:travel", "yt-time", {"publish_at": at(-1)}, caption="e")  # YouTube's time only
        self.make_item("instagram:cooking", "cooking-due", {"instagram": {"publish_at": at(-2)}}, caption="f")
        _, out = self.run_due(dry_run=True)
        self.assertEqual(sorted(l for l in out.splitlines()),
                         ["would post: instagram:cooking / cooking-due", "would post: instagram:travel / due",
                          "would post: instagram:travel / soon"])
        self.assertEqual(self.fake.posts, [])
        results, _ = self.run_due()
        self.assertEqual(sorted(r.item for r in results if r.url), ["cooking-due", "due", "soon"])
        left = {p.name for p in self.settings.queue_dir(self.settings.resolve("instagram:travel")).iterdir()}
        self.assertEqual(left, {"later", "no-time", "yt-time"})

    def test_early_upload_waits_for_the_publish_time(self):
        when = datetime.now(timezone.utc) + timedelta(minutes=4)
        self.make_item("instagram:travel", "r", {"instagram": {"publish_at": when.isoformat()}}, caption="x")
        clock = self.clock
        published_at = []
        orig_call = instagram._call

        def call(method, url, **kw):
            if url.endswith("/media_publish"):
                published_at.append(clock["t"])
            return orig_call(method, url, **kw)
        with mock.patch.object(instagram, "_call", call):
            results, out = self.run_upload("instagram:travel", ["r"])
        self.assertTrue(results[0].url, out)
        self.assertIn("Going live at", out)
        self.assertGreaterEqual(published_at[0], when)
        self.assertLess(published_at[0] - when, timedelta(seconds=16))

    def test_now_publishes_without_waiting(self):
        self.make_item("instagram:travel", "r", {"instagram": {"publish_at": at(5)}}, caption="x")
        with mock.patch.object(instagram.time, "sleep", side_effect=AssertionError("waited")):
            results, out = self.run_upload("instagram:travel", ["r"], now=True)
        self.assertTrue(results[0].url, out)
        self.assertNotIn("Going live", out)

    def test_a_second_run_is_skipped_while_one_is_posting(self):
        with scheduler.lock(self.settings):
            with self.assertRaises(scheduler.Busy):
                with scheduler.lock(self.settings):
                    pass
        with scheduler.lock(self.settings):  # released again
            pass

    def test_stale_lock_is_taken_over(self):
        self.settings.log_dir.mkdir(parents=True, exist_ok=True)
        path = self.settings.log_dir / "scheduler.lock"
        path.write_text("123")
        import os, time
        old = time.time() - scheduler.STALE_LOCK - 60
        os.utime(path, (old, old))
        with scheduler.lock(self.settings):
            pass
        self.assertFalse(path.exists())

    def test_cli_due_and_status(self):
        self.make_item("instagram:cooking", "later", {"instagram": {"publish_at": at(90)}}, caption="x")
        out = io.StringIO()
        import os
        with mock.patch("sys.stdout", out), mock.patch.object(scheduler, "task_status", return_value=None), \
             mock.patch.dict(os.environ, {"UPLOADER_ROOT": str(self.root)}):
            self.assertEqual(cli.main(["due", "--quiet"]), 0)
            self.assertEqual(out.getvalue(), "")                     # nothing due: the 5-minute log stays empty
            cli.main(["schedule", "status"])
        self.assertIn("Background scheduling: off", out.getvalue())
        self.assertIn("instagram:cooking / later", out.getvalue())

    def test_check_explains_the_schedule(self):
        self.make_item("instagram:travel", "a", {"instagram": {"publish_at": at(90)}}, caption="x")
        self.make_item("instagram:travel", "b", {"publish_at": at(90)}, caption="x")
        from social_uploader import library, service
        acc = self.settings.resolve("instagram:travel")
        self.assertIn("not due yet: uploads from", service.check(self.settings, library.find(self.settings, acc, "a")))
        self.assertIn("set instagram.publish_at", service.check(self.settings, library.find(self.settings, acc, "b")))


if __name__ == "__main__":
    import unittest
    unittest.main()
