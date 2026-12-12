#!/usr/bin/env python3
"""
One-click Instagram Reels uploader (companion to youtube_upload.py).

Posts the video in a folder as an Instagram Reel through the official
Instagram API (Instagram Login), using the same video folders as YouTube.

Usage:
    python instagram_upload.py --login                      # once: save your access token (see INSTAGRAM_SETUP.md)
    python instagram_upload.py --account                    # show the connected account, token expiry, posting quota
    python instagram_upload.py "videos/part-11"             # post one folder as a Reel
    python instagram_upload.py "videos" --all               # post every folder that is due and not posted yet
    python instagram_upload.py "videos/part-11" --dry-run   # check without posting
    --now     post even if the folder's publish time is still in the future
    --force   post again even if instagram.json says it was already posted

Caption, first match wins:
    1. instagram_caption.txt in the folder
    2. "caption" in the "instagram" block of metadata.json
    3. description.txt / "description" (YouTube text), with #shorts removed

Optional "instagram" block in metadata.json:
    "instagram": {
        "caption": "...",
        "publish_at": "2026-12-22T20:00:00+05:30",  # default: the YouTube publish_at; "" = post right away
        "thumb_offset_ms": 1500,                     # frame used as the cover
        "cover_url": "https://...jpg",               # or a public image URL as the cover
        "collaborators": ["username1"],              # up to 3
        "is_ai_generated": true,                     # default: contains_synthetic_media
        "skip": false                                # true = never post this folder to Instagram
    }

The Instagram API cannot schedule posts. A folder whose publish time is in
the future is skipped until it is due; run this (or the MCP tool) at or after
that time, e.g. from Windows Task Scheduler.

After posting, an "instagram.json" receipt is written in the folder so the
same video is never posted twice.
"""

import argparse
import getpass
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import requests
except ImportError:
    sys.exit("Missing libraries. Run:  pip install -r requirements.txt")

HERE = Path(__file__).resolve().parent
TOKEN_FILE = HERE / "instagram_token.json"
API = "https://graph.instagram.com/v27.0"
REFRESH_URL = "https://graph.instagram.com/refresh_access_token"

VIDEO_EXT = {".mp4", ".mov"}
RECEIPT = "instagram.json"
CAPTION_FILE = "instagram_caption.txt"
MAX_CAPTION = 2200
MAX_HASHTAGS = 30
MAX_MENTIONS = 20
PROCESS_TIMEOUT = 20 * 60  # seconds to wait for Instagram to process a video
TIMEOUT = (15, 120)        # connect, read


class ApiError(Exception):
    def __init__(self, message, code=None, transient=False):
        super().__init__(message)
        self.code = code
        self.transient = transient


# --------------------------------------------------------------------------- http
def _call(method, url, *, params=None, data=None, headers=None, body=None, timeout=TIMEOUT):
    """One request. Errors never include the URL, which can carry the token."""
    try:
        r = requests.request(method, url, params=params, data=body if body is not None else data,
                             headers=headers, timeout=timeout)
    except requests.RequestException as e:
        raise ApiError(f"Network error talking to Instagram ({type(e).__name__})", transient=True) from None
    try:
        payload = r.json()
    except ValueError:
        payload = {}
    if r.status_code >= 400 or (isinstance(payload, dict) and "error" in payload):
        err = payload.get("error", {}) if isinstance(payload, dict) else {}
        if isinstance(err, dict):
            msg = err.get("error_user_msg") or err.get("message") or r.reason
            code = err.get("code")
            transient = bool(err.get("is_transient")) or r.status_code >= 500 or code in (1, 2)
        else:
            msg, code, transient = str(err) or r.reason, None, r.status_code >= 500
        if isinstance(payload, dict) and payload.get("debug_info"):
            msg = payload["debug_info"].get("message", msg)
            transient = payload["debug_info"].get("retriable", transient)
        raise ApiError(f"Instagram API error {r.status_code}: {msg}", code=code, transient=transient)
    return payload


def _retry(fn, what, attempts=4):
    for i in range(attempts):
        try:
            return fn()
        except ApiError as e:
            if not e.transient or i == attempts - 1:
                raise
            wait = 5 * (2 ** i)
            print(f"\n  {what}: temporary problem ({e}), retrying in {wait}s...")
            time.sleep(wait)


# --------------------------------------------------------------------------- auth
def _now():
    return datetime.now(timezone.utc)


def save_token(tok):
    TOKEN_FILE.write_text(json.dumps(tok, indent=2), encoding="utf-8")


def login():
    print("Paste the access token from the Meta App Dashboard")
    print("(Instagram > API setup with Instagram login > Generate token). It is not shown while you paste.")
    token = getpass.getpass("Access token: ").strip()
    if not token:
        sys.exit("No token entered.")
    me = _call("GET", f"{API}/me", params={"fields": "user_id,username", "access_token": token})
    me = (me.get("data") or [me])[0] if isinstance(me, dict) else {}
    if not me.get("user_id"):
        sys.exit("That token did not return an Instagram account. Generate a new one and try again.")
    now = _now()
    tok = {
        "access_token": token,
        "user_id": str(me["user_id"]),
        "username": me.get("username", ""),
        "saved_at": now.isoformat(timespec="seconds"),
        "refreshed_at": now.isoformat(timespec="seconds"),
        # Dashboard tokens last 60 days; refreshed automatically once they are a day old.
        "expires_at": (now + timedelta(days=60)).isoformat(timespec="seconds"),
    }
    save_token(tok)
    print(f"✓ Connected to Instagram account @{tok['username']}. Saved to {TOKEN_FILE.name}")
    return tok


def get_account():
    """Load the saved token, refreshing it (another 60 days) once it is over a day old."""
    if not TOKEN_FILE.exists():
        raise SystemExit(
            f"Not connected to Instagram yet ({TOKEN_FILE.name} not found).\n"
            "Run:  python instagram_upload.py --login   (see INSTAGRAM_SETUP.md)"
        )
    tok = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    expires = datetime.fromisoformat(tok["expires_at"])
    if expires <= _now():
        raise SystemExit("The Instagram token has expired. Generate a new one and run --login again.")
    if _now() - datetime.fromisoformat(tok["refreshed_at"]) > timedelta(days=1):
        try:
            r = _call("GET", REFRESH_URL, params={"grant_type": "ig_refresh_token", "access_token": tok["access_token"]})
            tok["access_token"] = r["access_token"]
            tok["refreshed_at"] = _now().isoformat(timespec="seconds")
            tok["expires_at"] = (_now() + timedelta(seconds=int(r.get("expires_in", 5184000)))).isoformat(timespec="seconds")
            save_token(tok)
        except ApiError as e:
            days = (expires - _now()).days
            print(f"  (Could not refresh the Instagram token: {e}. It still works for {days} more day(s).)")
    return tok


def account_info(tok):
    lines = [f"account:  @{tok['username']} (id {tok['user_id']})",
             f"token:    valid until {tok['expires_at'][:10]} (refreshed automatically when used)"]
    try:
        q = _call("GET", f"{API}/{tok['user_id']}/content_publishing_limit",
                  params={"fields": "quota_usage,config", "access_token": tok["access_token"]})
        d = (q.get("data") or [{}])[0]
        total = (d.get("config") or {}).get("quota_total", "?")
        lines.append(f"quota:    {d.get('quota_usage', '?')} of {total} posts used in the last 24 h")
    except ApiError as e:
        lines.append(f"quota:    could not read ({e})")
    return "\n".join(lines)


# --------------------------------------------------------------------------- job
def _find_video(folder, meta):
    if meta.get("video"):
        return folder / meta["video"]
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT)
    return files[0] if files else None


def _clean_youtube_text(text):
    text = re.sub(r"(?i)(?<!\w)#shorts\b", "", text)
    text = "\n".join(line.rstrip() for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _parse_time(value):
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("publish_at needs a timezone, e.g. 2026-12-20T18:30:00+05:30")
    return dt


def load_job(folder: Path):
    meta_path = folder / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    ig = meta.get("instagram") or {}

    video = _find_video(folder, meta)
    if not video or not video.exists():
        raise ValueError(f"No .mp4 or .mov video found in {folder} (Instagram accepts only these)")
    if video.suffix.lower() not in VIDEO_EXT:
        raise ValueError(f"{video.name}: Instagram accepts only .mp4 or .mov")

    cap_file = folder / CAPTION_FILE
    if cap_file.exists():
        caption, source = cap_file.read_text(encoding="utf-8").strip(), CAPTION_FILE
    elif ig.get("caption"):
        caption, source = ig["caption"].strip(), "metadata.json instagram.caption"
    else:
        desc = folder / "description.txt"
        text = desc.read_text(encoding="utf-8") if desc.exists() else meta.get("description", "")
        caption, source = _clean_youtube_text(text), "description.txt (YouTube text, #shorts removed)"

    if len(caption) > MAX_CAPTION:
        raise ValueError(f"Caption is {len(caption)} characters; Instagram allows {MAX_CAPTION}.")
    hashtags = re.findall(r"(?<!\w)#\w+", caption)
    if len(hashtags) > MAX_HASHTAGS:
        raise ValueError(f"Caption has {len(hashtags)} hashtags; Instagram allows {MAX_HASHTAGS}.")
    if len(re.findall(r"(?<!\w)@\w+", caption)) > MAX_MENTIONS:
        raise ValueError(f"Caption has more than {MAX_MENTIONS} @mentions.")

    publish_at = _parse_time(ig["publish_at"] if "publish_at" in ig else meta.get("publish_at"))

    collaborators = ig.get("collaborators") or []
    if isinstance(collaborators, str):
        collaborators = [c.strip() for c in collaborators.split(",") if c.strip()]
    if len(collaborators) > 3:
        raise ValueError("Instagram allows at most 3 collaborators.")

    params = {"media_type": "REELS", "upload_type": "resumable", "caption": caption}
    if collaborators:
        params["collaborators"] = json.dumps([c.lstrip("@") for c in collaborators])
    if ig.get("cover_url"):
        params["cover_url"] = ig["cover_url"]
    elif ig.get("thumb_offset_ms") is not None:
        params["thumb_offset"] = str(int(ig["thumb_offset_ms"]))
    ai = ig.get("is_ai_generated", meta.get("contains_synthetic_media", False))
    if ai:
        params["is_ai_generated"] = "true"

    return {
        "folder": folder,
        "video": video,
        "caption": caption,
        "caption_source": source,
        "hashtags": len(hashtags),
        "publish_at": publish_at,
        "skip": bool(ig.get("skip", False)),
        "params": params,
    }


def due(job, now=None):
    return job["publish_at"] is None or job["publish_at"] <= (now or _now())


# --------------------------------------------------------------------------- upload
class _ProgressFile:
    """File wrapper that reports upload progress and gives requests a length."""

    def __init__(self, path):
        self.f = open(path, "rb")
        self.size = path.stat().st_size
        self.sent = 0
        self.last = -1

    def __len__(self):
        return self.size

    def read(self, n=-1):
        chunk = self.f.read(n if n and n > 0 else 1024 * 1024)
        self.sent += len(chunk)
        pct = int(self.sent * 100 / self.size) if self.size else 100
        if pct != self.last:
            print(f"\r  Uploading... {pct}%", end="", flush=True)
            self.last = pct
        return chunk

    def close(self):
        self.f.close()


def _upload_file(uri, token, video):
    def attempt():
        pf = _ProgressFile(video)
        try:
            return _call("POST", uri, body=pf, timeout=(15, 600), headers={
                "Authorization": f"OAuth {token}",
                "offset": "0",
                "file_size": str(pf.size),
            })
        finally:
            pf.close()
    res = _retry(attempt, "Upload")
    print("\r  Uploading... 100%")
    if isinstance(res, dict) and res.get("success") is False:
        raise ApiError(f"Upload failed: {res.get('message', res)}")


def _wait_until_ready(container_id, token):
    start = time.time()
    while True:
        st = _retry(lambda: _call("GET", f"{API}/{container_id}",
                                  params={"fields": "status_code,status", "access_token": token}), "Status check")
        code = st.get("status_code")
        if code == "FINISHED":
            print("\r  Processing... done      ")
            return
        if code in ("ERROR", "EXPIRED"):
            raise ApiError(f"Instagram could not process the video ({code}: {st.get('status', 'no details')})")
        if time.time() - start > PROCESS_TIMEOUT:
            raise ApiError("Instagram is still processing the video after 20 minutes; try again later.")
        print(f"\r  Processing... {int(time.time() - start)}s", end="", flush=True)
        time.sleep(5)


def upload(tok, job):
    v = job["video"]
    token = tok["access_token"]
    print(f"\n▶ {job['folder'].name} → Instagram Reel (@{tok['username']})")
    print(f"  File: {v.name} ({v.stat().st_size / 1_048_576:.1f} MB)")

    container = _retry(lambda: _call("POST", f"{API}/{tok['user_id']}/media",
                                     data={**job["params"], "access_token": token}), "Create post")
    cid, uri = container["id"], container.get("uri") or f"https://rupload.facebook.com/ig-api-upload/v27.0/{container['id']}"
    _upload_file(uri, token, v)
    _wait_until_ready(cid, token)

    pub = _call("POST", f"{API}/{tok['user_id']}/media_publish", data={"creation_id": cid, "access_token": token})
    media_id = pub["id"]
    try:
        url = _call("GET", f"{API}/{media_id}", params={"fields": "permalink", "access_token": token}).get("permalink")
    except ApiError:
        url = None
    url = url or f"https://www.instagram.com/{tok['username']}/"
    print(f"  ✓ Posted: {url}")

    receipt = {"media_id": media_id, "url": url, "account": tok["username"],
               "posted_at": datetime.now().isoformat(timespec="seconds")}
    (job["folder"] / RECEIPT).write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return receipt


def describe(job):
    j = job
    first = j["caption"].splitlines()[0] if j["caption"] else "(empty)"
    when = "now" if j["publish_at"] is None else j["publish_at"].isoformat()
    if j["publish_at"] and not due(j):
        when += "  (not due yet - will be skipped until then)"
    p = j["params"]
    cover = p.get("cover_url") or (f"frame at {p['thumb_offset']} ms" if "thumb_offset" in p else "Instagram's default frame")
    return "\n".join([
        f"  video:     {j['video'].name} ({j['video'].stat().st_size / 1_048_576:.1f} MB)",
        f"  caption:   {first[:80]}{'...' if len(first) > 80 else ''}",
        f"             {len(j['caption'])} chars, {j['hashtags']} hashtags, from {j['caption_source']}",
        f"  post at:   {when}",
        f"  cover:     {cover}",
        f"  AI label:  {'yes' if p.get('is_ai_generated') else 'no'}",
    ] + (["  SKIP:      instagram.skip is true"] if j["skip"] else []))


# --------------------------------------------------------------------------- cli
def main():
    ap = argparse.ArgumentParser(description="One-click Instagram Reels uploader")
    ap.add_argument("folder", nargs="?", help="Video folder (or parent folder with --all)")
    ap.add_argument("--all", action="store_true", help="Post every due, not-yet-posted subfolder")
    ap.add_argument("--dry-run", action="store_true", help="Check only, don't post")
    ap.add_argument("--force", action="store_true", help="Post again even if instagram.json exists")
    ap.add_argument("--now", action="store_true", help="Ignore publish_at and post now")
    ap.add_argument("--login", action="store_true", help="Save an access token from the Meta App Dashboard")
    ap.add_argument("--account", action="store_true", help="Show the connected account and posting quota")
    args = ap.parse_args()

    if args.login:
        login()
        return
    if args.account:
        print(account_info(get_account()))
        return
    if not args.folder:
        ap.error("give a video folder (or use --login / --account)")

    root = Path(args.folder).expanduser().resolve()
    if not root.is_dir():
        sys.exit(f"Not a folder: {root}")
    folders = sorted(p for p in root.iterdir() if p.is_dir()) if args.all else [root]

    jobs = []
    for f in folders:
        if (f / RECEIPT).exists() and not args.force:
            print(f"- skip (already on Instagram): {f.name}")
            continue
        try:
            job = load_job(f)
        except Exception as e:
            print(f"✗ {f.name}: {e}")
            continue
        if job["skip"]:
            print(f"- skip (instagram.skip is true): {f.name}")
            continue
        if not args.dry_run and not args.now and not due(job):
            print(f"- not due yet: {f.name} (post at {job['publish_at'].isoformat()}; use --now to post anyway)")
            continue
        jobs.append(job)

    if not jobs:
        sys.exit("Nothing to post.")

    if args.dry_run:
        for j in jobs:
            print(f"\n✓ {j['folder'].name}")
            print(describe(j))
        return

    tok = get_account()
    ok = 0
    for j in jobs:
        try:
            upload(tok, j)
            ok += 1
        except ApiError as e:
            print(f"\n  ✗ Post failed: {e}")
            if e.code in (4, 9, 17, 32, 613) or "limit" in str(e).lower():
                print("  Posting limit reached - try again later.")
                break
    print(f"\nDone: {ok}/{len(jobs)} posted.")


if __name__ == "__main__":
    try:
        main()
    except ApiError as e:
        sys.exit(f"✗ {e}")
