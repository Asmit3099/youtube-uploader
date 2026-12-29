"""MCP server: lets Claude list, check, stage and upload queue items.

Targets are "platform:account", e.g. youtube:cooking or instagram:travel (platform alone = its default account).
Uploads run in the background; poll job_status(job_id).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import library, scheduler, service
from .config import ConfigError, load_settings
from .logging_setup import configure
from .platforms.base import Reporter

try:  # mcp >= 2.x
    from mcp.server import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

mcp = _Server("youtube-uploader")
_jobs: dict[str, dict] = {}
_lock = threading.Lock()  # one upload at a time


def _settings():
    s = load_settings()
    configure(s)
    return s


class _JobReporter(Reporter):
    def __init__(self, job):
        self.job = job

    def info(self, message):
        super().info(message)
        self.job["log"] += [line for line in message.splitlines() if line.strip()]

    def progress(self, label, percent):
        line = f"  {label}... {percent}%"
        log = self.job["log"]
        if log and log[-1].lstrip().startswith(f"{label}..."):
            log[-1] = line
        else:
            log.append(line)


def _run_job_process(settings, spec: dict, job: dict) -> int:
    """Upload in a fresh process (social_uploader.jobrunner), so a long-running server never uploads
    with code older than what is on disk. Its JSON lines feed the job log and results."""
    reporter = _JobReporter(job)
    src = str(Path(__file__).resolve().parents[1])
    env = {**os.environ, "UPLOADER_ROOT": str(settings.root), "PYTHONUTF8": "1",
           "PYTHONPATH": os.pathsep.join(p for p in (src, os.environ.get("PYTHONPATH")) if p)}
    with subprocess.Popen(
            [sys.executable, "-m", "social_uploader.jobrunner", json.dumps(spec)],
            stdin=subprocess.DEVNULL,  # never the MCP pipe
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
            cwd=str(settings.root), env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        for line in proc.stdout:
            try:
                msg = json.loads(line)
            except ValueError:
                msg = None
            if not isinstance(msg, dict):
                if line.strip():
                    job["log"].append(line.rstrip())  # e.g. a traceback
            elif msg.get("kind") == "progress":
                reporter.progress(msg["label"], msg["percent"])
            elif msg.get("kind") == "result":
                job["results"].append(msg["result"])
            elif msg.get("kind") == "log":
                job["log"] += [ln for ln in str(msg.get("text", "")).splitlines() if ln.strip()]
    return proc.returncode


def _error(e: Exception) -> str:
    return f"ERROR: {e}"


@mcp.tool()
def list_accounts(online: bool = False) -> str:
    """List configured accounts per platform (e.g. youtube:cooking, instagram:travel) with their identity,
    login status and how many items are pending / uploaded. online=True also checks each login live."""
    try:
        rows = service.overview(_settings(), online=online)
    except ConfigError as e:
        return _error(e)
    return "\n".join(f"{r['account']}{' (default)' if r['default'] else ''}  {r['handle']}  "
                     f"pending {r['pending']}, uploaded {r['uploaded']}  - {r['status']}" for r in rows)


@mcp.tool()
def list_media(target: str = "", status: str = "pending") -> str:
    """List queue items. target: "" (all accounts), a platform ("instagram") or "platform:account".
    status: pending, uploaded or all."""
    try:
        s = _settings()
        if not target:
            accounts = s.all_accounts()
        elif ":" not in target and target.lower() in s.accounts:
            accounts = list(s.accounts[target.lower()].values())
        else:
            accounts = [s.resolve(target)]
        out = []
        for a in accounts:
            its = library.items(s, a, None if status == "all" else status)
            out.append(f"{a.key} ({a.handle}) - {status}: {len(its)}")
            out += [f"  {'✓' if i.status == 'uploaded' else '•'} {i.name}" + (f"  →  {i.url}" if i.url else "")
                    for i in its]
        return f"Media root: {s.media_root}\n" + "\n".join(out)
    except ConfigError as e:
        return _error(e)


@mcp.tool()
def check_media(target: str, item: str = "") -> str:
    """Dry run: validate one item (or all pending items when item is empty) for a target such as
    youtube:cooking. Shows title/caption, schedule, cover and AI label. Uploads nothing."""
    try:
        s = _settings()
        account = s.resolve(target)
        its = service.resolve_items(s, account, [item] if item else None)
    except ConfigError as e:
        return _error(e)
    if not its:
        return f"Nothing pending in {account.key}."
    out = []
    for i in its:
        try:
            out.append(service.check(s, i))
        except (ValueError, OSError) as e:
            out.append(f"✗ {i.name}: {e}")
    return "\n\n".join(out)


@mcp.tool()
def upload_media(target: str, items: list[str] | None = None, all_pending: bool = False,
                 force: bool = False, now: bool = False) -> str:
    """Upload (publish) queue items to one account in the background; returns a job id for job_status.
    Instagram items are Reels, photo posts, carousels or stories, as check_media shows.
    Uploads are public or scheduled according to each item's metadata: confirm with the user first.

    target: "youtube:cooking", "instagram:travel", ... items: item folder names (or unique prefixes).
    all_pending: upload every pending item instead of naming them.
    force: upload again even if already uploaded. now: Instagram only - ignore publish_at and post now.
    Finished items move from pending/ to uploaded/."""
    try:
        s = _settings()
        account = s.resolve(target)
        if not items and not all_pending:
            return "ERROR: name the items to upload, or set all_pending=true."
        its = service.resolve_items(s, account, items or None)
    except ConfigError as e:
        return _error(e)
    if not its:
        return f"Nothing pending in {account.key}."
    job_id = uuid.uuid4().hex[:8]
    job = _jobs[job_id] = {"state": "queued", "target": account.key, "log": [], "results": [],
                           "started_at": datetime.now().isoformat(timespec="seconds")}

    spec = {"target": account.key, "items": [i.name for i in its], "force": force, "now": now}

    def run():
        with _lock:
            job["state"] = "running"
            try:
                code = _run_job_process(s, spec, job)
                job["state"] = "done" if code == 0 else "failed"
                if code:
                    job["log"].append(f"FAILED: upload process exited with code {code}")
            except Exception as e:  # noqa: BLE001 - surface anything to the job log
                job["state"] = "failed"
                job["log"].append(f"FAILED: {e}")
            finally:
                job["finished_at"] = datetime.now().isoformat(timespec="seconds")

    threading.Thread(target=run, daemon=True).start()
    time.sleep(2)
    return f"Upload started for {len(its)} item(s). job_id={job_id}\n" + job_status(job_id)


@mcp.tool()
def job_status(job_id: str) -> str:
    """Progress and results of an upload job started by upload_media."""
    job = _jobs.get(job_id)
    if not job:
        return f"No job {job_id} (jobs are forgotten when the app restarts; check list_media with status=uploaded)."
    out = [f"state: {job['state']}  target: {job['target']}"] + job["log"][-15:]
    for r in job["results"]:
        out.append(f"RESULT {r['item']}: " + (r.get("url") or ("ERROR " + r["error"] if r.get("error") else r.get("skipped", ""))))
    return "\n".join(out)


@mcp.tool()
def stage_media(source_paths: list[str], targets: list[str], instagram_type: str = "", name: str = "",
                copy: bool = False) -> str:
    """Put media into the pending queue of one or more accounts (e.g. targets=["instagram:travel", "youtube:cooking"]).

    source_paths: absolute Windows paths. One folder, one video or one photo; or several photos/videos,
    which become an Instagram carousel (2-20 files, in the given order).
    instagram_type: reel | post | carousel | story ("" = automatic: video = reel, photo = post,
    several files = carousel). For YouTube, a photo becomes a short vertical video.
    Photos on Instagram are posted as photos (needs Google Drive photo hosting: `uploader login drive`); type "reel" turns a photo
    into a 6-second video instead. Videos are hard-linked (no extra disk space) unless copy=True.
    To reuse a YouTube item for Instagram, stage its folder; a single video also brings the thumbnail.* /
    cover.* beside it (the Reel cover) when it is the only video in that folder."""
    try:
        s = _settings()
        staged = library.stage(s, [Path(p) for p in source_paths], [s.resolve(t) for t in targets],
                               name=name or None, copy=copy, as_type=instagram_type or None)
    except (ConfigError, OSError) as e:
        return _error(e)
    out = []
    for i in staged:
        try:
            out.append(f"✓ {i.account.key}: {i.path}\n" + service.check(s, i))
        except (ValueError, OSError) as e:
            out.append(f"✓ {i.account.key}: {i.path}\n  (not ready yet: {e})")
    return "\n\n".join(out)


@mcp.tool()
def prepare_media(target: str, video_path: str, title: str, description: str = "", instagram_caption: str = "",
                  tags: list[str] | None = None, privacy: str = "private", publish_at: str = "",
                  playlist: str = "", category: str = "22", made_for_kids: bool = False,
                  notify_subscribers: bool = True, language: str = "", contains_synthetic_media: bool = False,
                  thumbnail_path: str = "", instagram_type: str = "", name: str = "", move_files: bool = False) -> str:
    """Create a ready-to-upload item in an account's pending queue from a video file plus details.

    target: "youtube:cooking", "instagram:travel", ... video_path / thumbnail_path: absolute paths on this computer.
    privacy (YouTube): public | unlisted | private. publish_at: ISO time, e.g. 2026-12-15T18:30:00+05:30
    (YouTube: upload it now and YouTube publishes it then; Instagram: posted then automatically, see
    schedule_post). instagram_caption: caption for Instagram (default: description).
    instagram_type: reel (default for a video) or story. For photos and carousels use stage_media.
    Returns the item name and a dry-run check."""
    # Check everything first: a failed call must leave no half-made item (and the video where it was).
    try:
        s = _settings()
        account = s.resolve(target)
        src = Path(video_path).expanduser()
        if not src.is_file():
            return f"ERROR: video not found: {src}"
        thumb = Path(thumbnail_path).expanduser() if thumbnail_path else None
        if thumb and not thumb.is_file():
            return f"ERROR: thumbnail not found: {thumb}"
        if instagram_type and instagram_type not in ("reel", "story"):
            return "ERROR: instagram_type for a video is reel or story (use stage_media for photos and carousels)."
        when = scheduler.parse_when(publish_at).isoformat(timespec="seconds") if publish_at else ""
    except (ConfigError, ValueError, OSError) as e:
        return _error(e)
    meta = {"title": title, "tags": tags or [], "category": category, "privacy": privacy,
            "publish_at": when if account.platform == "youtube" else "", "playlist": playlist,
            "made_for_kids": made_for_kids, "notify_subscribers": notify_subscribers,
            "contains_synthetic_media": contains_synthetic_media}
    if language:
        meta["language"] = language
    if instagram_type:
        meta["instagram"] = {"type": instagram_type}
    if when and account.platform == "instagram":
        meta.setdefault("instagram", {})["publish_at"] = when  # posted then by background scheduling

    item_name = library.slug(name or title)
    dest = s.queue_dir(account, "pending") / item_name
    if dest.exists():
        dest = dest.with_name(f"{item_name}-{datetime.now():%Y%m%d-%H%M%S}")
    building = dest.with_name(f".{dest.name}.preparing")  # hidden from the queue until complete
    moved = False
    try:
        building.mkdir(parents=True)
        if move_files:
            shutil.move(str(src), str(building / src.name))
            moved = True
        else:
            shutil.copy2(src, building / src.name)
        if thumb:
            shutil.copy2(thumb, building / ("thumbnail" + thumb.suffix.lower()))
        (building / "metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        if description:
            (building / "description.txt").write_text(description, encoding="utf-8")
        if instagram_caption:
            (building / "instagram_caption.txt").write_text(instagram_caption, encoding="utf-8")
        item = library.MediaItem(account, "pending", building)
        check = service.check(s, item)  # validates title, caption length, ...
        building.rename(dest)
    except (ConfigError, ValueError, OSError) as e:
        if moved and (building / src.name).exists():
            shutil.move(str(building / src.name), str(src))  # give the video back
        shutil.rmtree(building, ignore_errors=True)
        return _error(e)
    return f"Prepared {account.key} / {dest.name}\n\n" + check.replace(building.name, dest.name)


def _find(target: str, item: str):
    s = _settings()
    account = s.resolve(target)
    try:
        return s, library.find(s, account, item)                # a pending item first
    except ConfigError:
        return s, library.find(s, account, item, status=None)   # so a posted one gets a clear message


def _background_note(s) -> str:
    if scheduler.task_status():
        return "Background scheduling is on: Instagram posts go out at their time while this PC is awake."
    return ("WARNING: background scheduling is OFF, so scheduled Instagram posts won't go out by themselves. "
            "The user can turn it on with:  uploader.bat schedule on")


@mcp.tool()
def schedule_post(target: str, item: str, publish_at: str, instagram_caption: str = "") -> str:
    """Schedule a pending item (or change its time). Confirm the time, account and caption with the user first.

    target: "instagram:cooking", "youtube:cooking", ... item: item name or unique prefix (see list_media).
    publish_at: e.g. "2026-12-15T18:30:00+05:30" or "2026-12-15 18:30" (no timezone = this PC's time);
    "" removes the schedule (the item then waits for a manual upload).
    Instagram: posted automatically at that time (uploaded ~10 minutes early, goes live on the minute).
    YouTube: still needs upload_media; it is uploaded as private and YouTube publishes it at that time.
    instagram_caption: optionally replace the Instagram caption at the same time (Instagram items only).
    Returns the dry-run check."""
    try:
        s, it = _find(target, item)
        if instagram_caption and it.account.platform != "instagram":
            return "ERROR: instagram_caption is for Instagram items; use set_caption for a YouTube description."
        if instagram_caption:
            scheduler.set_caption(it, instagram_caption)
        scheduler.set_time(it, scheduler.parse_when(publish_at) if publish_at.strip() else None)
        out = [f"{'Scheduled' if publish_at.strip() else 'Schedule removed'}: {it.account.key} / {it.name}",
               service.check(s, it)]
        if it.account.platform == "instagram" and publish_at.strip():
            out.append(_background_note(s))
        elif it.account.platform == "youtube" and publish_at.strip():
            out.append("Next: upload it with upload_media (after the user's OK); YouTube keeps it private until then.")
        return "\n\n".join(out)
    except (ConfigError, ValueError, OSError) as e:
        return _error(e)


@mcp.tool()
def set_caption(target: str, item: str, caption: str) -> str:
    """Replace the caption of a pending item: the Instagram caption, or the YouTube description.
    Show the user the new text first. Returns the dry-run check."""
    try:
        s, it = _find(target, item)
        if not caption.strip():
            return "ERROR: the caption is empty."
        scheduler.set_caption(it, caption)
        return f"Caption updated: {it.account.key} / {it.name}\n\n" + service.check(s, it)
    except (ConfigError, ValueError, OSError) as e:
        return _error(e)


@mcp.tool()
def scheduled_posts() -> str:
    """Everything scheduled: Instagram posts waiting for their time, YouTube items with a publish time that
    still need uploading, and whether background scheduling is on."""
    try:
        s = _settings()
        out = [_background_note(s), ""]
        ig = scheduler.upcoming(s)
        out.append("Instagram (posted automatically):" if ig else "Instagram: nothing scheduled.")
        out += [f"  {when.astimezone():%a %d %b %Y %H:%M}  {name}" for name, when in ig]
        yt = scheduler.youtube_scheduled(s)
        if yt:
            out += ["", "YouTube, pending with a publish time (upload them; YouTube publishes at the time):"]
            out += [f"  {when.astimezone():%a %d %b %Y %H:%M}  {name}" for name, when in yt]
        return "\n".join(out)
    except (ConfigError, ValueError, OSError) as e:
        return _error(e)


def main():
    mcp.run()


if __name__ == "__main__":
    main()
