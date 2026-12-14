"""YouTube uploads (YouTube Data API v3), one OAuth token per channel/account."""

from __future__ import annotations

import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path

from ..config import Account, ConfigError, Settings
from ..library import IMAGE_EXT, VIDEO_EXT, MediaItem
from .base import Reporter, UploadError

NAME = "youtube"
RECEIPT = "uploaded.json"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",  # thumbnails + playlists
]
RETRY_STATUS = {500, 502, 503, 504}
NETWORK_ERRORS = (ConnectionError, TimeoutError, OSError)  # socket/httplib2 errors are OSError subclasses
MAX_RETRIES = 10
CATEGORIES = {
    "film": "1", "autos": "2", "music": "10", "pets": "15", "sports": "17",
    "travel": "19", "gaming": "20", "people": "22", "blogs": "22", "comedy": "23",
    "entertainment": "24", "news": "25", "howto": "26", "education": "27",
    "science": "28", "tech": "28", "nonprofit": "29",
}


def _google():
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload
    except ImportError:
        raise ConfigError("Google libraries missing. Run:  .venv\\Scripts\\python.exe -m pip install -r requirements.txt") from None
    return Request, Credentials, InstalledAppFlow, build, HttpError, MediaFileUpload


# --------------------------------------------------------------------------- auth
def connect(settings: Settings, account: Account, interactive: bool = False):
    """An authorised YouTube client for this account. interactive=True may open a browser login,
    also when the saved login has expired or was revoked."""
    Request, Credentials, InstalledAppFlow, build, _, _ = _google()
    from google.auth.exceptions import RefreshError
    token_file = settings.youtube_token_file(account)
    creds = Credentials.from_authorized_user_file(str(token_file), SCOPES) if token_file.exists() else None
    if not creds or not creds.valid:
        refreshed = False
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                refreshed = True
            except RefreshError:  # revoked, password changed, or a "Testing" app's 7-day limit
                if not interactive:
                    raise ConfigError(f"The YouTube login for {account.key} has expired or was revoked. "
                                      f"Run:  uploader login {account.key}") from None
        if not refreshed:
            if not interactive:
                raise ConfigError(f"{account.key} is not logged in ({token_file.name} missing or invalid). "
                                  f"Run:  uploader login {account.key}")
            if not settings.youtube_client_secret.exists():
                raise ConfigError(f"YouTube client secret not found at {settings.youtube_client_secret}. "
                                  "See docs/youtube.md step 1, then set YOUTUBE_CLIENT_SECRET_FILE in .env.")
            flow = InstalledAppFlow.from_client_secrets_file(str(settings.youtube_client_secret), SCOPES)
            creds = flow.run_local_server(port=0, prompt="consent")  # the user logs in in their browser
        token_file.parent.mkdir(parents=True, exist_ok=True)
        token_file.write_text(creds.to_json(), encoding="utf-8")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def channel_title(yt) -> str:
    res = yt.channels().list(part="snippet", mine=True).execute()
    items = res.get("items") or []
    return items[0]["snippet"]["title"] if items else "(no channel)"


def status(settings: Settings, account: Account, online: bool = False) -> str:
    token_file = settings.youtube_token_file(account)
    if not token_file.exists():
        return f"not logged in (run: uploader login {account.key})"
    if not online:
        return "logged in"
    try:
        return f"logged in as channel '{channel_title(connect(settings, account))}'"
    except Exception as e:  # noqa: BLE001 - report any auth/network problem as status text
        return f"login problem: {e}"


# --------------------------------------------------------------------------- job
def _find_one(folder: Path, exts, preferred_stem=None):
    files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in exts)
    if preferred_stem:
        for p in files:
            if p.stem.lower() == preferred_stem:
                return p
    return files[0] if files else None


def load_job(folder: Path) -> dict:
    meta_path = folder / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}

    video = folder / meta["video"] if meta.get("video") else _find_one(folder, VIDEO_EXT)
    if not video or not video.exists():
        raise ValueError(f"No video file found in {folder}")

    thumb = folder / meta["thumbnail"] if meta.get("thumbnail") else _find_one(folder, IMAGE_EXT - {".webp"}, "thumbnail")
    if thumb and not meta.get("thumbnail") and thumb.stem.lower() in ("cover", "source"):
        thumb = None  # cover.* is the vertical Instagram cover; source.* the photo a Reel was made from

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
    publish_at = meta.get("publish_at")
    if publish_at:
        dt = datetime.fromisoformat(publish_at)
        if dt.tzinfo is None:
            raise ValueError("publish_at needs a timezone, e.g. 2026-12-20T18:30:00+05:30")
        publish_at = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        privacy = "private"  # YouTube requires private for scheduled videos

    body = {
        "snippet": {"title": title, "description": description, "tags": tags, "categoryId": category},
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


def is_due(item: MediaItem) -> bool:
    return True  # YouTube schedules natively (publishAt), so uploading early is fine


def describe(item: MediaItem, settings=None) -> str:
    j = load_job(item.path)
    s = j["body"]
    size = j["video"].stat().st_size / 1_048_576
    return "\n".join([
        f"  video:     {j['video'].name} ({size:.1f} MB)",
        f"  thumbnail: {j['thumbnail'].name if j['thumbnail'] else '(none)'}",
        f"  title:     {s['snippet']['title']}",
        f"  privacy:   {s['status']['privacyStatus']}  publishAt: {s['status'].get('publishAt', '-')}",
        f"  tags:      {', '.join(s['snippet']['tags']) or '-'}",
        f"  playlist:  {j['playlist'] or '-'}",
    ])


# --------------------------------------------------------------------------- upload
def _resumable_upload(request, reporter: Reporter):
    _, _, _, _, HttpError, _ = _google()
    response, retry, last = None, 0, -1
    while response is None:
        try:
            st, response = request.next_chunk()
            if st:
                pct = int(st.progress() * 100)
                if pct != last:
                    reporter.progress("Uploading", pct)
                    last = pct
        except HttpError as e:
            if e.resp.status not in RETRY_STATUS:
                raise
            retry += 1
        except (ConnectionError, TimeoutError, OSError):
            retry += 1
        else:
            continue
        if retry > MAX_RETRIES:
            raise UploadError("Too many network retries, giving up.")
        wait = random.random() * (2 ** retry)
        reporter.info(f"  Network hiccup, retrying in {wait:.1f}s...")
        time.sleep(wait)
    reporter.progress("Uploading", 100)
    return response


def _find_or_create_playlist(yt, name, privacy, reporter):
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
    reporter.info(f"  Created playlist '{name}'")
    return res["id"]


def upload(yt, item: MediaItem, reporter: Reporter, now: bool = False) -> dict:  # now: YouTube schedules itself
    _, _, _, _, HttpError, MediaFileUpload = _google()
    job = load_job(item.path)
    v = job["video"]
    reporter.info(f"\n▶ {job['body']['snippet']['title']}  →  {item.account.key}")
    reporter.info(f"  File: {v.name} ({v.stat().st_size / 1_048_576:.1f} MB)")
    try:
        media = MediaFileUpload(str(v), chunksize=8 * 1024 * 1024, resumable=True)
        request = yt.videos().insert(part=",".join(job["body"].keys()), body=job["body"],
                                     media_body=media, notifySubscribers=job["notify"])
        res = _resumable_upload(request, reporter)
    except HttpError as e:
        msg = str(e)
        raise UploadError(f"Upload failed: {msg}", limit_reached="quota" in msg.lower() or "uploadLimitExceeded" in msg) from None
    vid = res["id"]
    url = f"https://youtu.be/{vid}"
    reporter.info(f"  ✓ Uploaded: {url}")
    receipt = {"video_id": vid, "url": url, "title": job["body"]["snippet"]["title"], "account": item.account.name,
               "uploaded_at": datetime.now().isoformat(timespec="seconds")}
    if job["body"]["status"].get("publishAt"):
        receipt["scheduled_for"] = job["body"]["status"]["publishAt"]
    _save(item, receipt)  # the video is up: record it before anything else can fail

    if job["playlist"]:
        try:
            pl_id = _find_or_create_playlist(yt, job["playlist"], job["body"]["status"]["privacyStatus"], reporter)
            yt.playlistItems().insert(part="snippet", body={"snippet": {
                "playlistId": pl_id, "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()
            reporter.info(f"  ✓ Added to playlist '{job['playlist']}'")
            receipt["playlist"] = job["playlist"]
            _save(item, receipt)
        except (HttpError, *NETWORK_ERRORS) as e:
            reporter.info(f"  ✗ Playlist step failed: {e}  (add it in YouTube Studio)")

    if job["thumbnail"]:
        receipt["thumbnail"] = set_thumbnail(yt, vid, job["thumbnail"], reporter)
        _save(item, receipt)
    return receipt


def _save(item: MediaItem, receipt: dict) -> None:
    item.receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------- thumbnail
PROCESSING_TIMEOUT = 15 * 60  # seconds
PROCESSING_POLL = 10


def wait_until_processed(yt, vid: str, reporter: Reporter, timeout: float | None = None,
                         poll: float | None = None) -> bool | None:
    """Wait for YouTube to finish processing a video. True: processed. False: processing failed.
    None: still processing when the time ran out."""
    _, _, _, _, HttpError, _ = _google()
    reporter.info("  Waiting for YouTube to finish processing (a Short only keeps a thumbnail set after that)...")
    deadline = time.monotonic() + (PROCESSING_TIMEOUT if timeout is None else timeout)
    poll = PROCESSING_POLL if poll is None else poll
    while True:
        try:
            items = yt.videos().list(part="processingDetails,status", id=vid).execute().get("items") or []
        except (HttpError, *NETWORK_ERRORS):
            items = []  # try again at the next poll
        if items:
            processing = (items[0].get("processingDetails") or {}).get("processingStatus")
            upload = (items[0].get("status") or {}).get("uploadStatus")
            if processing == "succeeded" or upload == "processed":
                return True
            if processing in ("failed", "terminated") or upload in ("failed", "rejected", "deleted"):
                reporter.info(f"  ✗ YouTube could not process the video ({processing or upload})")
                return False
        if time.monotonic() >= deadline:
            return None
        time.sleep(poll)


def set_thumbnail(yt, vid: str, thumb: Path, reporter: Reporter, wait: bool = True) -> bool:
    """Set a custom thumbnail. YouTube's docs: for a Short, set it only once processing has finished,
    or it might not be applied to the Short (while the normal video thumbnail does change)."""
    _, _, _, _, HttpError, MediaFileUpload = _google()
    if wait:
        done = wait_until_processed(yt, vid, reporter)
        if done is False:
            return False
        if done is None:
            reporter.info("  Still processing; setting the thumbnail anyway. If the Short doesn't show it, run later:\n"
                          "    uploader thumbnail youtube:<account> <item>")
    try:
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb))).execute()
    except NETWORK_ERRORS as e:
        reporter.info(f"  ✗ Thumbnail failed ({type(e).__name__}: {e}). Try again later:\n"
                      "    uploader thumbnail youtube:<account> <item>")
        return False
    except HttpError as e:
        reason = str(getattr(e, "reason", e))
        reporter.info(f"  ✗ Thumbnail failed: {reason}")
        if "too many thumbnails" in reason.lower():
            reporter.info("    (YouTube limits how many thumbnails a channel sets in a short time. Try again later:\n"
                          "     uploader thumbnail youtube:<account> <item>)")
        else:
            reporter.info("    (Custom thumbnails need a phone-verified channel: youtube.com/verify)")
        return False
    reporter.info(f"  ✓ Thumbnail set ({thumb.name})")
    return True


def reapply_thumbnail(settings: Settings, item: MediaItem, reporter: Reporter) -> bool:
    """Set an uploaded item's thumbnail again (e.g. a Short whose thumbnail was set before processing ended)."""
    vid = (item.receipt or {}).get("video_id")
    if not vid:
        raise ValueError(f"{item.name} has no YouTube upload receipt ({RECEIPT})")
    thumb = load_job(item.path)["thumbnail"]
    if not thumb:
        raise ValueError(f"{item.name}: no thumbnail image in the folder")
    yt = connect(settings, item.account)
    ok = set_thumbnail(yt, vid, thumb, reporter)
    if ok:  # a failed retry leaves the earlier thumbnail (and the receipt) as they were
        item.receipt_path.write_text(json.dumps({**item.receipt, "thumbnail": True}, indent=2), encoding="utf-8")
    return ok
