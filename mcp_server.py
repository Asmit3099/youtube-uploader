#!/usr/bin/env python3
"""
YouTube Uploader - local MCP server.

Lets Claude (desktop app, any chat linked to this computer, or Claude Code)
upload videos with youtube_upload.py directly, natively on Windows.

Tools:
  list_videos            - show video folders and whether they're uploaded
  prepare_video_folder   - make a video folder from a video file + title/description/etc.
  check_video            - dry-run validation of a folder (no upload)
  upload_video           - start uploading a folder (runs in background)
  upload_status          - progress / result of an upload job (YouTube or Instagram)
  instagram_account      - connected Instagram account, token expiry, posting quota
  instagram_check        - dry-run check of a folder for Instagram (no posting)
  instagram_post         - post a folder as an Instagram Reel (runs in background)

Register it in Claude desktop: see MCP_SETUP.md.
"""

import io
import json
import shutil
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import youtube_upload as yu  # noqa: E402
import instagram_upload as ig  # noqa: E402

try:  # mcp >= 2.x
    from mcp.server import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

VIDEOS_DIR = HERE / "videos"
VIDEOS_DIR.mkdir(exist_ok=True)

mcp = _Server("youtube-uploader")

_jobs: dict = {}
_upload_lock = threading.Lock()  # one upload at a time (YouTube is happier, logs stay clean)


class _JobLog(io.TextIOBase):
    def __init__(self, job):
        self.job = job

    def write(self, s):
        # progress lines use \r - keep only the latest state of each line
        for part in s.replace("\r", "\n").split("\n"):
            if part.strip():
                if part.strip().startswith("Uploading...") and self.job["log"] and \
                        self.job["log"][-1].strip().startswith("Uploading..."):
                    self.job["log"][-1] = part
                else:
                    self.job["log"].append(part)
        return len(s)


def _resolve(folder: str) -> Path:
    p = Path(folder).expanduser()
    if not p.is_absolute():
        p = VIDEOS_DIR / p
    return p.resolve()


def _youtube_worker(job, folders, force, now):
    yt = yu.get_youtube()
    for f in folders:
        if (f / yu.RECEIPT).exists() and not force:
            print(f"- skip (already uploaded): {f.name}")
            continue
        try:
            receipt = yu.upload(yt, yu.load_job(f))
            job["results"].append({"folder": str(f), **receipt})
        except Exception as e:  # keep going with the next folder
            print(f"✗ {f.name}: {e}")
            job["results"].append({"folder": str(f), "error": str(e)})
            if "quota" in str(e).lower() or "uploadLimitExceeded" in str(e):
                print("Daily upload limit reached - stopping.")
                break


def _instagram_worker(job, folders, force, now):
    tok = ig.get_account()
    for f in folders:
        if (f / ig.RECEIPT).exists() and not force:
            print(f"- skip (already on Instagram): {f.name}")
            continue
        try:
            j = ig.load_job(f)
            if j["skip"]:
                print(f"- skip (instagram.skip is true): {f.name}")
                continue
            if not now and not ig.due(j):
                print(f"- not due yet: {f.name} (post at {j['publish_at'].isoformat()})")
                continue
            receipt = ig.upload(tok, j)
            job["results"].append({"folder": str(f), **receipt})
        except Exception as e:  # keep going with the next folder
            print(f"✗ {f.name}: {e}")
            job["results"].append({"folder": str(f), "error": str(e)})
            if getattr(e, "code", None) in (4, 9, 17, 32, 613) or "limit" in str(e).lower():
                print("Posting limit reached - stopping.")
                break


def _start_job(worker, folders, force=False, now=False):
    job_id = uuid.uuid4().hex[:8]
    _jobs[job_id] = {"state": "queued", "log": [], "results": [],
                     "started_at": datetime.now().isoformat(timespec="seconds")}
    threading.Thread(target=_run_job, args=(job_id, worker, folders, force, now), daemon=True).start()
    time.sleep(2)
    return job_id


def _run_job(job_id: str, worker, folders: list, force: bool, now: bool):
    job = _jobs[job_id]
    with _upload_lock:
        job["state"] = "running"
        old_stdout = sys.stdout
        sys.stdout = _JobLog(job)  # MCP transport already holds the real stdout
        try:
            worker(job, folders, force, now)
            job["state"] = "done"
        except BaseException as e:  # includes sys.exit from missing client_secret
            job["state"] = "failed"
            job["log"].append(f"FAILED: {e}")
        finally:
            sys.stdout = old_stdout
            job["finished_at"] = datetime.now().isoformat(timespec="seconds")


@mcp.tool()
def list_videos() -> str:
    """List the video folders in the uploader's videos directory and whether each was uploaded to
    YouTube and posted to Instagram (with links)."""
    rows = []
    for d in sorted(p for p in VIDEOS_DIR.iterdir() if p.is_dir()):
        r = d / yu.RECEIPT
        if r.exists():
            rows.append(f"✓ {d.name}  →  {json.loads(r.read_text()).get('url')}")
        else:
            rows.append(f"• {d.name}  (pending)")
        rows[-1] += f"   | Instagram: {_instagram_state(d)}"
    return f"Videos directory: {VIDEOS_DIR}\n" + ("\n".join(rows) or "(empty)")


def _instagram_state(d: Path) -> str:
    r = d / ig.RECEIPT
    if r.exists():
        return json.loads(r.read_text(encoding="utf-8")).get("url", "posted")
    try:
        j = ig.load_job(d)
    except Exception as e:
        return f"can't post ({e})"
    if j["skip"]:
        return "skipped"
    if not ig.due(j):
        return f"due {j['publish_at'].isoformat()}"
    return "pending"


@mcp.tool()
def prepare_video_folder(
    video_path: str,
    title: str,
    description: str = "",
    tags: list[str] | None = None,
    privacy: str = "private",
    publish_at: str = "",
    playlist: str = "",
    category: str = "22",
    made_for_kids: bool = False,
    notify_subscribers: bool = True,
    language: str = "",
    contains_synthetic_media: bool = False,
    thumbnail_path: str = "",
    folder_name: str = "",
    move_files: bool = False,
) -> str:
    """Create a ready-to-upload folder inside the videos directory.

    video_path / thumbnail_path: absolute Windows paths of existing files on this computer.
    privacy: public | unlisted | private. publish_at: ISO time with timezone, e.g. 2026-12-20T18:30:00+05:30
    (schedules the video). category: name (education, gaming, music, tech, ...) or numeric ID.
    move_files: move instead of copy. Returns the folder path to pass to upload_video.
    """
    src = Path(video_path).expanduser()
    if not src.is_file():
        return f"ERROR: video not found: {src}"
    name = folder_name or "".join(c if c.isalnum() or c in " -_" else "" for c in title).strip()[:60] or src.stem
    dest = VIDEOS_DIR / name
    if dest.exists() and any(dest.iterdir()):
        dest = VIDEOS_DIR / f"{name} {datetime.now():%Y%m%d-%H%M%S}"
    dest.mkdir(parents=True, exist_ok=True)

    op = shutil.move if move_files else shutil.copy2
    op(str(src), str(dest / src.name))
    if thumbnail_path:
        t = Path(thumbnail_path).expanduser()
        if not t.is_file():
            return f"ERROR: thumbnail not found: {t}"
        op(str(t), str(dest / ("thumbnail" + t.suffix.lower())))

    meta = {
        "title": title,
        "tags": tags or [],
        "category": category,
        "privacy": privacy,
        "publish_at": publish_at,
        "playlist": playlist,
        "made_for_kids": made_for_kids,
        "notify_subscribers": notify_subscribers,
        "contains_synthetic_media": contains_synthetic_media,
    }
    if language:
        meta["language"] = language
    (dest / "metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    if description:
        (dest / "description.txt").write_text(description, encoding="utf-8")
    return f"Prepared: {dest}\n\n" + check_video(str(dest))


@mcp.tool()
def check_video(folder: str) -> str:
    """Validate a video folder without uploading (dry run). folder: absolute path or a name inside the videos directory."""
    f = _resolve(folder)
    if not f.is_dir():
        return f"ERROR: not a folder: {f}"
    try:
        j = yu.load_job(f)
    except Exception as e:
        return f"✗ {f.name}: {e}"
    s = j["body"]
    return "\n".join([
        f"✓ {f}",
        f"video:     {j['video'].name} ({j['video'].stat().st_size / 1_048_576:.1f} MB)",
        f"thumbnail: {j['thumbnail'].name if j['thumbnail'] else '(none)'}",
        f"title:     {s['snippet']['title']}",
        f"privacy:   {s['status']['privacyStatus']}   publishAt: {s['status'].get('publishAt', '-')}",
        f"tags:      {', '.join(s['snippet']['tags']) or '-'}",
        f"playlist:  {j['playlist'] or '-'}",
        f"already uploaded: {'yes' if (f / yu.RECEIPT).exists() else 'no'}",
    ])


@mcp.tool()
def upload_video(folder: str, all_subfolders: bool = False, force: bool = False) -> str:
    """Start uploading a video folder to YouTube in the background. Returns a job id; poll upload_status(job_id).

    folder: absolute path or a name inside the videos directory.
    all_subfolders: treat folder as a parent and upload every pending subfolder.
    force: re-upload even if already uploaded.
    """
    f = _resolve(folder)
    if not f.is_dir():
        return f"ERROR: not a folder: {f}"
    folders = sorted(p for p in f.iterdir() if p.is_dir()) if all_subfolders else [f]
    job_id = _start_job(_youtube_worker, folders, force)
    return f"Upload started. job_id={job_id}\n" + upload_status(job_id)


@mcp.tool()
def instagram_account() -> str:
    """Show the connected Instagram account, when its access token expires, and posting quota used in the last 24 h."""
    try:
        return ig.account_info(ig.get_account())
    except SystemExit as e:
        return f"ERROR: {e}"
    except ig.ApiError as e:
        return f"ERROR: {e}"


@mcp.tool()
def instagram_check(folder: str) -> str:
    """Check a video folder for posting to Instagram as a Reel, without posting (dry run).
    Shows the caption source, publish time, cover and AI label. folder: absolute path or a name inside the videos directory."""
    f = _resolve(folder)
    if not f.is_dir():
        return f"ERROR: not a folder: {f}"
    try:
        j = ig.load_job(f)
    except Exception as e:
        return f"✗ {f.name}: {e}"
    posted = (f / ig.RECEIPT).exists()
    return "\n".join([f"✓ {f}", ig.describe(j), f"  already on Instagram: {'yes' if posted else 'no'}",
                      "", "Full caption:", j["caption"]])


@mcp.tool()
def instagram_post(folder: str, all_subfolders: bool = False, force: bool = False, now: bool = False) -> str:
    """Post a video folder to Instagram as a Reel, in the background. Returns a job id; poll upload_status(job_id).
    Instagram posts are always public and cannot be scheduled: a folder whose publish_at is in the future
    is skipped unless now=True.

    folder: absolute path or a name inside the videos directory.
    all_subfolders: treat folder as a parent and post every due, not-yet-posted subfolder.
    force: post again even if already posted. now: ignore publish_at and post immediately.
    """
    f = _resolve(folder)
    if not f.is_dir():
        return f"ERROR: not a folder: {f}"
    folders = sorted(p for p in f.iterdir() if p.is_dir()) if all_subfolders else [f]
    job_id = _start_job(_instagram_worker, folders, force, now)
    return f"Instagram post started. job_id={job_id}\n" + upload_status(job_id)


@mcp.tool()
def upload_status(job_id: str) -> str:
    """Progress and results of a job started by upload_video or instagram_post."""
    job = _jobs.get(job_id)
    if not job:
        return f"No job {job_id} (jobs are forgotten when the desktop app restarts; check list_videos)."
    out = [f"state: {job['state']}"] + job["log"][-15:]
    for r in job["results"]:
        out.append(f"RESULT {Path(r['folder']).name}: {r.get('url') or 'ERROR ' + r.get('error', '')}")
    return "\n".join(out)


if __name__ == "__main__":
    mcp.run()
