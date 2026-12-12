#!/usr/bin/env python3
"""
One-click YouTube uploader.

Uploads a video + title + description + thumbnail + tags + privacy/schedule
+ playlist, all from one folder, using the official YouTube Data API v3.

Usage:
    python youtube_upload.py                  # opens a folder picker
    python youtube_upload.py "videos/my-video"  # upload one video folder
    python youtube_upload.py "videos" --all     # upload every pending folder inside "videos"
    python youtube_upload.py "videos/my-video" --dry-run   # check without uploading

Each video folder looks like:
    my-video/
        anything.mp4          (the video: mp4/mov/mkv/avi/webm...)
        thumbnail.jpg         (optional: jpg/png, < 2 MB, 1280x720 recommended)
        description.txt       (optional: overrides "description" in metadata.json)
        metadata.json         (title, tags, privacy, etc. - see metadata.example.json)

After a successful upload, an "uploaded.json" receipt is written in the folder
so the same video is never uploaded twice.
"""

import argparse
import json
import os
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload
except ImportError:
    sys.exit("Missing libraries. Run:  pip install -r requirements.txt")

HERE = Path(__file__).resolve().parent
CLIENT_SECRET = HERE / "client_secret.json"
TOKEN_FILE = HERE / "token.json"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",  # needed for thumbnails + playlists
]

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp"}
IMAGE_EXT = {".jpg", ".jpeg", ".png"}
RECEIPT = "uploaded.json"
RETRY_STATUS = {500, 502, 503, 504}
MAX_RETRIES = 10

# YouTube category IDs (most common). Full list: videoCategories.list
CATEGORIES = {
    "film": "1", "autos": "2", "music": "10", "pets": "15", "sports": "17",
    "travel": "19", "gaming": "20", "people": "22", "blogs": "22", "comedy": "23",
    "entertainment": "24", "news": "25", "howto": "26", "education": "27",
    "science": "28", "tech": "28", "nonprofit": "29",
}


# --------------------------------------------------------------------------- auth
def get_youtube():
    creds = None
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not CLIENT_SECRET.exists():
                sys.exit(
                    f"\n'client_secret.json' not found next to this script ({HERE}).\n"
                    "Follow SETUP.md step 1 to download it from Google Cloud Console."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES)
            # Opens your browser once to log in to the YouTube channel.
            creds = flow.run_local_server(port=0, prompt="consent")
        TOKEN_FILE.write_text(creds.to_json())
    return build("youtube", "v3", credentials=creds)


# --------------------------------------------------------------------------- helpers
def find_one(folder: Path, exts, preferred_stem=None):
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in exts)
    if preferred_stem:
        for p in files:
            if p.stem.lower() == preferred_stem:
                return p
    return files[0] if files else None


def load_job(folder: Path):
    meta_path = folder / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}

    video = folder / meta["video"] if meta.get("video") else find_one(folder, VIDEO_EXT)
    if not video or not video.exists():
        raise ValueError(f"No video file found in {folder}")

    thumb = None
    if meta.get("thumbnail"):
        thumb = folder / meta["thumbnail"]
    else:
        thumb = find_one(folder, IMAGE_EXT, preferred_stem="thumbnail")

    desc_file = folder / "description.txt"
    description = desc_file.read_text(encoding="utf-8") if desc_file.exists() else meta.get("description", "")

    title = (meta.get("title") or video.stem).strip()
    if len(title) > 100:
        raise ValueError(f"Title is {len(title)} chars; YouTube max is 100.")
    if "<" in title or ">" in title or "<" in description or ">" in description:
        raise ValueError("Title/description cannot contain '<' or '>' characters.")
    if len(description.encode("utf-8")) > 5000:
        raise ValueError("Description is over 5000 bytes.")

    tags = meta.get("tags", [])
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    if sum(len(t) for t in tags) + len(tags) > 500:
        raise ValueError("Tags total more than 500 characters.")

    category = str(meta.get("category", "22"))
    category = CATEGORIES.get(category.lower(), category)

    privacy = meta.get("privacy", "private").lower()
    publish_at = meta.get("publish_at")  # e.g. "2026-12-20T18:30:00+05:30"
    if publish_at:
        dt = datetime.fromisoformat(publish_at)
        if dt.tzinfo is None:
            raise ValueError("publish_at needs a timezone, e.g. 2026-12-20T18:30:00+05:30")
        publish_at = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        privacy = "private"  # YouTube requires private for scheduled videos

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": category,
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": bool(meta.get("made_for_kids", False)),
            "embeddable": meta.get("embeddable", True),
            "license": meta.get("license", "youtube"),
            "publicStatsViewable": meta.get("public_stats", True),
        },
    }
    if publish_at:
        body["status"]["publishAt"] = publish_at
    if meta.get("language"):
        body["snippet"]["defaultLanguage"] = meta["language"]
        body["snippet"]["defaultAudioLanguage"] = meta["language"]
    if "contains_synthetic_media" in meta:
        body["status"]["containsSyntheticMedia"] = bool(meta["contains_synthetic_media"])
    if meta.get("recording_date"):
        body["recordingDetails"] = {"recordingDate": meta["recording_date"] + "T00:00:00Z"}

    return {
        "folder": folder,
        "video": video,
        "thumbnail": thumb if thumb and thumb.exists() else None,
        "body": body,
        "playlist": meta.get("playlist"),
        "notify": meta.get("notify_subscribers", True),
    }


def resumable_upload(request):
    response, retry = None, 0
    last_pct = -1
    while response is None:
        try:
            status, response = request.next_chunk()
            if status:
                pct = int(status.progress() * 100)
                if pct != last_pct:
                    print(f"\r  Uploading... {pct}%", end="", flush=True)
                    last_pct = pct
        except HttpError as e:
            if e.resp.status not in RETRY_STATUS:
                raise
            retry += 1
        except (ConnectionError, TimeoutError, OSError):
            retry += 1
        else:
            continue
        if retry > MAX_RETRIES:
            raise RuntimeError("Too many retries, giving up.")
        wait = random.random() * (2 ** retry)
        print(f"\n  Network hiccup, retrying in {wait:.1f}s...")
        time.sleep(wait)
    print("\r  Uploading... 100%")
    return response


def find_or_create_playlist(yt, name, privacy):
    req = yt.playlists().list(part="snippet", mine=True, maxResults=50)
    while req:
        res = req.execute()
        for pl in res.get("items", []):
            if pl["snippet"]["title"].strip().lower() == name.strip().lower():
                return pl["id"]
        req = yt.playlists().list_next(req, res)
    res = yt.playlists().insert(
        part="snippet,status",
        body={"snippet": {"title": name}, "status": {"privacyStatus": privacy if privacy != "private" else "public"}},
    ).execute()
    print(f"  Created playlist '{name}'")
    return res["id"]


# --------------------------------------------------------------------------- main upload
def upload(yt, job):
    v = job["video"]
    size_mb = v.stat().st_size / 1_048_576
    print(f"\n▶ {job['body']['snippet']['title']}")
    print(f"  File: {v.name} ({size_mb:.1f} MB)")

    media = MediaFileUpload(str(v), chunksize=8 * 1024 * 1024, resumable=True)
    request = yt.videos().insert(
        part=",".join(job["body"].keys()),
        body=job["body"],
        media_body=media,
        notifySubscribers=job["notify"],
    )
    res = resumable_upload(request)
    vid = res["id"]
    url = f"https://youtu.be/{vid}"
    print(f"  ✓ Uploaded: {url}")
    receipt = {"video_id": vid, "url": url, "uploaded_at": datetime.now().isoformat(timespec="seconds")}

    if job["thumbnail"]:
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(job["thumbnail"]))).execute()
            print(f"  ✓ Thumbnail set ({job['thumbnail'].name})")
            receipt["thumbnail"] = True
        except HttpError as e:
            print(f"  ✗ Thumbnail failed: {e.reason if hasattr(e, 'reason') else e}")
            print("    (Custom thumbnails need a phone-verified channel: youtube.com/verify)")
            receipt["thumbnail"] = False

    if job["playlist"]:
        try:
            pl_id = find_or_create_playlist(yt, job["playlist"], job["body"]["status"]["privacyStatus"])
            yt.playlistItems().insert(
                part="snippet",
                body={"snippet": {"playlistId": pl_id, "resourceId": {"kind": "youtube#video", "videoId": vid}}},
            ).execute()
            print(f"  ✓ Added to playlist '{job['playlist']}'")
            receipt["playlist"] = job["playlist"]
        except HttpError as e:
            print(f"  ✗ Playlist step failed: {e}")

    (job["folder"] / RECEIPT).write_text(json.dumps(receipt, indent=2))
    return receipt


def pick_folder():
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        path = filedialog.askdirectory(title="Choose the video folder to upload")
        root.destroy()
        return path
    except Exception:
        return input("Path to the video folder: ").strip().strip('"')


def main():
    ap = argparse.ArgumentParser(description="One-click YouTube uploader")
    ap.add_argument("folder", nargs="?", help="Video folder (or parent folder with --all)")
    ap.add_argument("--all", action="store_true", help="Upload every not-yet-uploaded subfolder")
    ap.add_argument("--dry-run", action="store_true", help="Validate only, don't upload")
    ap.add_argument("--force", action="store_true", help="Re-upload even if uploaded.json exists")
    args = ap.parse_args()

    folder = args.folder or pick_folder()
    if not folder:
        sys.exit("No folder chosen.")
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        sys.exit(f"Not a folder: {root}")

    folders = sorted(p for p in root.iterdir() if p.is_dir()) if args.all else [root]

    jobs = []
    for f in folders:
        if (f / RECEIPT).exists() and not args.force:
            print(f"- skip (already uploaded): {f.name}")
            continue
        try:
            jobs.append(load_job(f))
        except Exception as e:
            print(f"✗ {f.name}: {e}")

    if not jobs:
        sys.exit("Nothing to upload.")

    if args.dry_run:
        for j in jobs:
            s = j["body"]
            print(f"\n✓ {j['folder'].name}")
            print(f"  video:     {j['video'].name}")
            print(f"  thumbnail: {j['thumbnail'].name if j['thumbnail'] else '(none)'}")
            print(f"  title:     {s['snippet']['title']}")
            print(f"  privacy:   {s['status']['privacyStatus']}  publishAt: {s['status'].get('publishAt', '-')}")
            print(f"  tags:      {', '.join(s['snippet']['tags']) or '-'}")
            print(f"  playlist:  {j['playlist'] or '-'}")
        return

    yt = get_youtube()
    ok = 0
    for j in jobs:
        try:
            upload(yt, j)
            ok += 1
        except HttpError as e:
            msg = str(e)
            print(f"\n  ✗ Upload failed: {msg}")
            if "quota" in msg.lower() or "uploadLimitExceeded" in msg:
                print("  Daily limit reached - try again tomorrow (resets at midnight Pacific time).")
                break
        except Exception as e:
            print(f"\n  ✗ Upload failed: {e}")
    print(f"\nDone: {ok}/{len(jobs)} uploaded.")


if __name__ == "__main__":
    main()
