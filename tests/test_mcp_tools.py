"""The scheduling and caption tools, called the way a Claude chat calls them."""
import json
import os
import time
from datetime import datetime, timedelta, timezone
from unittest import mock

from test_instagram import InstagramCase

from social_uploader import library, mcp_server, scheduler


def later(hours=24):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).astimezone()


class ToolsTest(InstagramCase):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.dict(os.environ, {"UPLOADER_ROOT": str(self.root)}),
                  mock.patch.object(scheduler, "task_status", return_value="15-12-2026 18:25")):
            p.start()
            self.addCleanup(p.stop)

    def meta(self, target, name):
        acc = self.settings.resolve(target)
        return json.loads((self.settings.queue_dir(acc) / name / "metadata.json").read_text(encoding="utf-8"))

    def test_schedule_instagram_item_with_caption(self):
        self.make_item("instagram:cooking", "part-04-reel", {"title": "t", "publish_at": later(30).isoformat()})
        when = later().replace(microsecond=0)
        out = mcp_server.schedule_post("instagram:cooking", "part-04", when.isoformat(), "New caption #x")
        self.assertIn("Scheduled: instagram:cooking / part-04-reel", out)
        self.assertIn("Background scheduling is on", out)
        self.assertIn("from instagram_caption.txt", out)
        m = self.meta("instagram:cooking", "part-04-reel")
        self.assertEqual(datetime.fromisoformat(m["instagram"]["publish_at"]), when)
        acc = self.settings.resolve("instagram:cooking")
        self.assertEqual([n for n, _ in scheduler.upcoming(self.settings)], ["instagram:cooking / part-04-reel"])
        self.assertEqual((self.settings.queue_dir(acc) / "part-04-reel" / "instagram_caption.txt").read_text(encoding="utf-8"),
                         "New caption #x\n")
        out = mcp_server.schedule_post("instagram:cooking", "part-04", "")
        self.assertIn("Schedule removed", out)
        self.assertNotIn("instagram", self.meta("instagram:cooking", "part-04-reel"))
        self.assertEqual(scheduler.upcoming(self.settings), [])

    def test_local_time_without_timezone(self):
        self.make_item("instagram:travel", "r", caption="x")
        day = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
        mcp_server.schedule_post("instagram:travel", "r", f"{day} 18:30")
        when = datetime.fromisoformat(self.meta("instagram:travel", "r")["instagram"]["publish_at"])
        self.assertIsNotNone(when.tzinfo)
        self.assertEqual(when.strftime("%Y-%m-%d %H:%M"), f"{day} 18:30")

    def test_youtube_schedule_sets_publish_at(self):
        self.make_item("youtube:cooking", "ep9", {"title": "T"})
        when = later().replace(microsecond=0)
        out = mcp_server.schedule_post("youtube:cooking", "ep9", when.isoformat())
        self.assertIn("upload it with upload_media", out)
        self.assertEqual(datetime.fromisoformat(self.meta("youtube:cooking", "ep9")["publish_at"]), when)
        self.assertIn("youtube:cooking / ep9", mcp_server.scheduled_posts())
        self.assertIn("ERROR", mcp_server.schedule_post("youtube:cooking", "ep9", when.isoformat(), "cap"))

    def test_bad_requests_are_explained_and_change_nothing(self):
        self.make_item("instagram:travel", "r", {"title": "t"}, caption="old")
        past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        self.assertIn("not in the future", mcp_server.schedule_post("instagram:travel", "r", past))
        self.assertIn("Not a date and time", mcp_server.schedule_post("instagram:travel", "r", "tomorrow evening"))
        self.assertIn("No ", mcp_server.schedule_post("instagram:travel", "nope", later().isoformat()))
        self.assertEqual(self.meta("instagram:travel", "r"), {"title": "t"})
        self.make_item("instagram:travel", "done", {"title": "t"}, status="uploaded")
        self.assertIn("already posted", mcp_server.schedule_post("instagram:travel", "done", later().isoformat()))
        self.assertIn("already posted", mcp_server.set_caption("instagram:travel", "done", "x"))

    def test_set_caption(self):
        self.make_item("instagram:travel", "r", {"title": "t"}, caption="old")
        out = mcp_server.set_caption("instagram:travel", "r", "  Fresh caption  ")
        self.assertIn("Caption updated", out)
        self.assertIn("Fresh caption", out)
        self.make_item("youtube:cooking", "ep", {"title": "T"})
        mcp_server.set_caption("youtube:cooking", "ep", "Desc")
        acc = self.settings.resolve("youtube:cooking")
        self.assertEqual((self.settings.queue_dir(acc) / "ep" / "description.txt").read_text(encoding="utf-8"), "Desc\n")

    def test_scheduled_posts_warns_when_background_is_off(self):
        self.make_item("instagram:travel", "r", {"instagram": {"publish_at": later().isoformat()}}, caption="x")
        with mock.patch.object(scheduler, "task_status", return_value=None):
            out = mcp_server.scheduled_posts()
        self.assertIn("background scheduling is OFF", out)
        self.assertIn("instagram:travel / r", out)

    def test_prepare_media_puts_the_instagram_time_where_the_scheduler_looks(self):
        video = self.root / "v.mp4"
        video.write_bytes(b"\0" * 100)
        when = later().replace(microsecond=0).isoformat()
        out = mcp_server.prepare_media("instagram:cooking", str(video), "My title", instagram_caption="Cap",
                                       publish_at=when)
        self.assertIn("Prepared instagram:cooking / my-title", out)
        m = self.meta("instagram:cooking", "my-title")
        self.assertEqual((m["publish_at"], m["instagram"]["publish_at"]), ("", when))
        self.assertEqual([n for n, _ in scheduler.upcoming(self.settings)], ["instagram:cooking / my-title"])
        mcp_server.prepare_media("youtube:cooking", str(video), "Yt", publish_at=when)
        self.assertEqual(self.meta("youtube:cooking", "yt")["publish_at"], when)

    def test_upload_runs_in_a_fresh_process(self):
        self.make_item("instagram:cooking", "later-1", {"instagram": {"publish_at": later().isoformat()}})
        out = mcp_server.upload_media("instagram:cooking", ["later-1"])
        job_id = out.split("job_id=")[1].split()[0]
        deadline = time.monotonic() + 60
        while mcp_server._jobs[job_id]["state"] in ("queued", "running") and time.monotonic() < deadline:
            time.sleep(0.2)
        job = mcp_server._jobs[job_id]
        self.assertEqual(job["state"], "done", job["log"])
        self.assertEqual(job["results"], [{"item": "later-1", "account": "instagram:cooking", "skipped": "not due yet"}])
        self.assertTrue(any("not due yet" in line for line in job["log"]))

    def test_failed_prepare_media_leaves_nothing_behind(self):
        video = self.root / "clip.mp4"
        video.write_bytes(b"0" * 100)
        out = mcp_server.prepare_media("instagram:cooking", str(video), "T", thumbnail_path=str(self.root / "no.jpg"),
                                       move_files=True)
        self.assertIn("thumbnail not found", out)
        out = mcp_server.prepare_media("youtube:cooking", str(video), "x" * 101, move_files=True)
        self.assertIn("ERROR", out)
        self.assertTrue(video.exists())  # moved in, then given back
        for target in ("instagram:cooking", "youtube:cooking"):
            queue = self.settings.queue_dir(self.settings.resolve(target))
            self.assertEqual(list(queue.iterdir()), [])



if __name__ == "__main__":
    import unittest
    unittest.main()
