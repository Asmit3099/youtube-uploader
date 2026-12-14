"""Instagram publishing (Instagram Platform API): Reels, photo posts, carousels and stories.

Videos are sent straight from disk (resumable upload). Photos must be fetched by Instagram from a
public URL, so they are converted to JPEG and hosted briefly on your Google Drive (see storage.py).

Tokens live in .env; config/accounts.toml says which token each account uses:
    EAA...  Unified login (newer Meta apps) or Facebook login. Host graph.facebook.com.
            One token can cover several Instagram accounts.
    IG...   Instagram login (older apps). One account, 60 days, renewed automatically;
            the renewed token is kept in secrets/instagram/token_state.json.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from .. import storage
from ..config import Account, ConfigError, Settings
from ..library import MediaItem
from ..media import feed_geometry, image_size, prepare_cover, prepare_image
from .base import Reporter, UploadError

NAME = "instagram"
RECEIPT = "instagram.json"
CAPTION_FILE = "instagram_caption.txt"
VIDEO_EXT = {".mp4", ".mov"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
TYPES = ("reel", "post", "carousel", "story")
MIN_CAROUSEL, MAX_CAROUSEL = 2, 20
EXTRA_PREFIXES = ("thumbnail", "source", "cover")
MAX_CAPTION, MAX_HASHTAGS, MAX_MENTIONS = 2200, 30, 20
PROCESS_TIMEOUT = 20 * 60
TIMEOUT = (15, 120)
LIMIT_CODES = (4, 9, 17, 32, 613)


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


def _retry(fn, what, reporter: Reporter, attempts=4):
    for i in range(attempts):
        try:
            return fn()
        except ApiError as e:
            if not e.transient or i == attempts - 1:
                raise
            wait = 5 * (2 ** i)
            reporter.info(f"  {what}: temporary problem ({e}), retrying in {wait}s...")
            time.sleep(wait)


def _paged(url, params):
    out = []
    while url:
        page = _call("GET", url, params=params)
        out += page.get("data", [])
        url, params = (page.get("paging") or {}).get("next"), None
    return out


# --------------------------------------------------------------------------- tokens & accounts
def _now():
    return datetime.now(timezone.utc)


def _state_file(settings: Settings) -> Path:
    return settings.secrets_dir / "instagram" / "token_state.json"


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:16]


def token_for(settings: Settings, var: str) -> str:
    """The usable token for a .env variable: a renewed Instagram-login token if we have one."""
    token = settings.secret(var)
    if not token.startswith("IG"):
        return token
    path = _state_file(settings)
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    entry = state.get(var)
    if not entry or entry.get("source") != _fingerprint(token):  # .env token changed: start over
        entry = {"source": _fingerprint(token), "token": token, "refreshed_at": _now().isoformat(),
                 "expires_at": (_now() + timedelta(days=60)).isoformat()}
    if datetime.fromisoformat(entry["expires_at"]) <= _now():
        raise ConfigError(f"The Instagram token in {var} has expired. Generate a new one and put it in .env.")
    if _now() - datetime.fromisoformat(entry["refreshed_at"]) > timedelta(days=1):
        try:
            r = _call("GET", settings.graph_instagram_url.rsplit("/", 1)[0] + "/refresh_access_token",
                      params={"grant_type": "ig_refresh_token", "access_token": entry["token"]})
            entry.update(token=r["access_token"], refreshed_at=_now().isoformat(),
                         expires_at=(_now() + timedelta(seconds=int(r.get("expires_in", 5184000)))).isoformat())
        except ApiError:
            pass  # still valid; try again next time
    state[var] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return entry["token"]


_discovered: dict[str, tuple[str, list[dict]]] = {}


def discover(settings: Settings, token: str) -> tuple[str, list[dict]]:
    """(login type, [{id, username}]) for a token. Cached per process."""
    key = _fingerprint(token)
    if key in _discovered:
        return _discovered[key]
    modes = ["instagram"] if token.startswith("IG") else ["unified", "facebook"] if token.startswith("EAA") \
        else ["instagram", "unified", "facebook"]
    problems = []
    for mode in modes:
        try:
            if mode == "instagram":
                me = _call("GET", f"{settings.graph_instagram_url}/me",
                           params={"fields": "user_id,username", "access_token": token})
                me = (me.get("data") or [me])[0]
                accs = [{"id": str(me["user_id"]), "username": me.get("username", "")}] if me.get("user_id") else []
            elif mode == "unified":
                accs = _paged(f"{settings.graph_facebook_url}/me/assigned_instagram_accounts",
                              {"fields": "id,username", "access_token": token})
            else:
                pages = _paged(f"{settings.graph_facebook_url}/me/accounts",
                               {"fields": "name,instagram_business_account{id,username}", "access_token": token})
                accs = [p["instagram_business_account"] for p in pages if p.get("instagram_business_account")]
            if accs:
                result = (mode, [{"id": str(a["id"]), "username": a.get("username", "")} for a in accs])
                _discovered[key] = result
                return result
            problems.append(f"{mode} login: no Instagram accounts")
        except ApiError as e:
            problems.append(f"{mode} login: {e}")
    raise ConfigError("This token can't reach any Instagram account (" + "; ".join(problems) + ")")


def connect(settings: Settings, account: Account, interactive: bool = False) -> dict:
    """Posting context {username, id, token, api, mode} for a configured account."""
    username = account.options.get("username", "").lstrip("@").lower()
    if not username:
        raise ConfigError(f"{account.key}: set username in {settings.accounts_file.name}")
    token = token_for(settings, account.options["token_env"])
    mode, accs = discover(settings, token)
    for a in accs:
        if a["username"].lower() == username:
            api = settings.graph_instagram_url if mode == "instagram" else settings.graph_facebook_url
            return {"username": a["username"], "id": a["id"], "token": token, "api": api, "mode": mode,
                    "settings": settings}
    found = ", ".join(f"@{a['username']}" for a in accs)
    raise ConfigError(f"{account.key}: @{username} isn't reachable with {account.options['token_env']} "
                      f"(it can reach: {found}). Share the account with your Meta app, or fix the username.")


def status(settings: Settings, account: Account, online: bool = False) -> str:
    username = account.options.get("username", "")
    var = account.options.get("token_env", "")
    if not username:
        return f"username not set in {settings.accounts_file.name}"
    try:
        settings.secret(var)
    except ConfigError:
        return f"{var} missing in .env"
    if not online:
        return f"token in {var}"
    try:
        ctx = connect(settings, account)
        q = _call("GET", f"{ctx['api']}/{ctx['id']}/content_publishing_limit",
                  params={"fields": "quota_usage,config", "access_token": ctx["token"]})
        d = (q.get("data") or [{}])[0]
        return (f"connected ({ctx['mode']} login), {d.get('quota_usage', '?')} of "
                f"{(d.get('config') or {}).get('quota_total', '?')} posts used in 24 h")
    except (ConfigError, ApiError) as e:
        return f"problem: {e}"


# --------------------------------------------------------------------------- job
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


def _is_extra(p: Path) -> bool:
    """Files in an item folder that are never posted: YouTube thumbnail, image a reel was made from, Reel cover."""
    return p.stem.lower().startswith(EXTRA_PREFIXES)


def media_files(folder: Path) -> list[Path]:
    """Postable files in name order (01.jpg, 02.mp4, ...)."""
    return sorted((p for p in folder.iterdir()
                   if p.is_file() and p.suffix.lower() in VIDEO_EXT | IMAGE_EXT and not _is_extra(p)),
                  key=lambda p: p.name.lower())


def cover_file(folder: Path, ig: dict) -> Path | None:
    """The image to use as a Reel cover: instagram.cover (a file name, or false for none), else
    cover.* (a vertical cover made for Instagram), else thumbnail.* (the YouTube thumbnail)."""
    choice = ig.get("cover", True)
    if choice is False:
        return None
    if isinstance(choice, str):
        f = folder / choice
        if not f.is_file():
            raise ValueError(f"instagram.cover: {choice} not found in {folder.name}")
        if f.suffix.lower() not in IMAGE_EXT:
            raise ValueError(f"instagram.cover: {choice} is not a .jpg/.png/.webp image")
        return f
    for stem in ("cover", "thumbnail"):
        found = sorted(p for p in folder.iterdir()
                       if p.is_file() and p.stem.lower() == stem and p.suffix.lower() in IMAGE_EXT)
        if found:
            return found[0]
    return None


def _caption(folder: Path, meta: dict, ig: dict) -> tuple[str, str]:
    cap_file = folder / CAPTION_FILE
    if cap_file.exists():
        return cap_file.read_text(encoding="utf-8").strip(), CAPTION_FILE
    if ig.get("caption"):
        return ig["caption"].strip(), "metadata.json instagram.caption"
    desc = folder / "description.txt"
    text = desc.read_text(encoding="utf-8") if desc.exists() else meta.get("description", "")
    return _clean_youtube_text(text), "description.txt (YouTube text, #shorts removed)"


def load_job(folder: Path) -> dict:
    """Read and validate an item folder. Type: instagram.type in metadata.json, else inferred
    (one video = reel, one photo = post, several files = carousel). Stories must be asked for."""
    meta_path = folder / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    ig = meta.get("instagram") or {}

    files = [folder / meta["video"]] if meta.get("video") else media_files(folder)
    for f in files:
        if not f.exists():
            raise ValueError(f"{f.name} not found in {folder.name}")
    other = [f.name for f in (folder.iterdir()) if f.is_file() and f.suffix.lower() in {".mkv", ".avi", ".webm", ".m4v"}]
    if not files:
        raise ValueError(f"No photo (.jpg/.png/.webp) or .mp4/.mov video in {folder.name}"
                         + (f" ({', '.join(other)}: Instagram accepts only .mp4 or .mov)" if other else ""))
    videos = [f for f in files if f.suffix.lower() in VIDEO_EXT]
    images = [f for f in files if f.suffix.lower() in IMAGE_EXT]

    kind = str(ig.get("type") or "").lower()
    if not kind:
        kind = "carousel" if len(files) > 1 else ("reel" if videos else "post")
    if kind not in TYPES:
        raise ValueError(f"instagram.type must be one of {', '.join(TYPES)}, not {kind!r}")
    if kind == "post" and videos and not images and len(videos) == 1:
        kind = "reel"   # Instagram publishes every feed video as a Reel
    if kind == "reel":
        if not videos:
            raise ValueError("A Reel needs a .mp4/.mov video. For a photo use type post or story, "
                             "or stage the photo with --as reel to turn it into a video.")
        files, images = [videos[0]], []
    elif kind in ("post", "story"):
        if len(files) != 1:
            raise ValueError(f"A {kind} takes one file; {folder.name} has {len(files)} "
                             f"({', '.join(f.name for f in files)}). Use type carousel for several.")
    elif not MIN_CAROUSEL <= len(files) <= MAX_CAROUSEL:
        raise ValueError(f"A carousel takes {MIN_CAROUSEL} to {MAX_CAROUSEL} photos/videos; {folder.name} has {len(files)}.")

    fit = ig.get("fit", "pad")
    if fit not in ("pad", "crop"):
        raise ValueError("instagram.fit must be pad or crop")

    caption, source = ("", "stories have no caption") if kind == "story" else _caption(folder, meta, ig)
    if len(caption) > MAX_CAPTION:
        raise ValueError(f"Caption is {len(caption)} characters; Instagram allows {MAX_CAPTION}.")
    hashtags = re.findall(r"(?<!\w)#\w+", caption)
    if len(hashtags) > MAX_HASHTAGS:
        raise ValueError(f"Caption has {len(hashtags)} hashtags; Instagram allows {MAX_HASHTAGS}.")
    if len(re.findall(r"(?<!\w)@\w+", caption)) > MAX_MENTIONS:
        raise ValueError(f"Caption has more than {MAX_MENTIONS} @mentions.")

    collaborators = ig.get("collaborators") or []
    if isinstance(collaborators, str):
        collaborators = [c.strip() for c in collaborators.split(",") if c.strip()]
    if len(collaborators) > 3:
        raise ValueError("Instagram allows at most 3 collaborators.")

    alt = ig.get("alt_text") or []
    alt = [alt] if isinstance(alt, str) else list(alt)

    # parameters of the top-level container (media and per-child fields are added at upload)
    params: dict[str, str] = {}
    if caption:
        params["caption"] = caption
    if collaborators and kind != "story":
        params["collaborators"] = json.dumps([c.lstrip("@") for c in collaborators])
    cover = None
    cover_fit = ig.get("cover_fit", "blur")
    if cover_fit not in ("blur", "crop"):
        raise ValueError("instagram.cover_fit must be blur or crop")
    if kind == "reel":
        if ig.get("cover_url"):
            params["cover_url"] = ig["cover_url"]
        elif ig.get("thumb_offset_ms") is not None:
            params["thumb_offset"] = str(int(ig["thumb_offset_ms"]))
        else:
            cover = cover_file(folder, ig)
        if ig.get("is_ai_generated", meta.get("contains_synthetic_media", False)):
            params["is_ai_generated"] = "true"
        if ig.get("share_to_feed") is False:
            params["share_to_feed"] = "false"
    if kind == "post" and alt:
        params["alt_text"] = alt[0]

    return {
        "folder": folder, "type": kind, "type_set": bool(ig.get("type")), "files": files, "images": images,
        "video": videos[0] if kind == "reel" else None,
        "caption": caption, "caption_source": source, "hashtags": len(hashtags),
        "publish_at": _parse_time(ig["publish_at"] if "publish_at" in ig else meta.get("publish_at")),
        "scheduled": bool(ig.get("publish_at")),
        "fit": fit, "alt_text": alt, "params": params, "cover": cover, "cover_fit": cover_fit,
        "ai_label": bool(ig.get("is_ai_generated", meta.get("contains_synthetic_media", False))),
    }


PREPARE_AHEAD = timedelta(minutes=10)


def is_due(item: MediaItem) -> bool:
    """The Instagram API can't schedule. An item with a publish time is uploaded from PREPARE_AHEAD
    before it, kept as a ready container, and published on the minute (see _publish)."""
    p = load_job(item.path)["publish_at"]
    return p is None or p - PREPARE_AHEAD <= _now()


def is_scheduled(item: MediaItem) -> bool:
    """Only items given an Instagram time of their own (instagram.publish_at) are posted by `uploader due`."""
    return load_job(item.path)["scheduled"]


def describe(item: MediaItem, settings: Settings | None = None) -> str:
    """Dry-run summary. Raises ValueError if the item can't be posted (including missing photo hosting)."""
    j = load_job(item.path)
    if j["images"] and settings is not None and not storage.configured(settings):
        raise ValueError(f"This {j['type']} has photos. {storage.setup_hint(settings)}")
    when = "now" if j["publish_at"] is None else j["publish_at"].isoformat()
    if j["publish_at"] and j["publish_at"] > _now():
        start = (j["publish_at"] - PREPARE_AHEAD).astimezone()
        when += (f"  (not due yet: uploads from {start:%H:%M}, goes live on time)" if start > _now()
                 else "  (due: uploads now, goes live on time)")
        if not j["scheduled"]:
            when += "\n             time comes from the YouTube metadata; set instagram.publish_at for `uploader due`"

    def size(f):
        return f"{f.stat().st_size / 1_048_576:.1f} MB"

    lines = [f"  type:      {j['type']}" + ("" if j["type_set"] else "  (inferred; set instagram.type to change)")]
    for n, f in enumerate(j["files"], 1):
        label = "file:" if len(j["files"]) == 1 else f"{n:>2}."
        extra = ""
        if f in j["images"]:
            extra = ", photo: sent as JPEG via photo hosting"
            try:
                w, h = image_size(f)
                if j["type"] == "story":
                    extra += f", {w}x{h}"
                else:
                    op, *_ , tw, th = feed_geometry(w, h, j["fit"])
                    done = {"pad": "padded", "crop": "cropped"}.get(op)
                    extra += f", {w}x{h}" + (f" -> {done} to {tw}x{th}" if done else "")
            except (ValueError, ConfigError, OSError):
                pass
        lines.append(f"  {label:<10} {f.name} ({size(f)}{extra})")
    if j["type"] == "story":
        lines.append("  caption:   (stories have no caption)")
    else:
        first = j["caption"].splitlines()[0] if j["caption"] else "(empty)"
        lines += [f"  caption:   {first[:80]}{'...' if len(first) > 80 else ''}",
                  f"             {len(j['caption'])} chars, {j['hashtags']} hashtags, from {j['caption_source']}"]
    lines.append(f"  post at:   {when}")
    p = j["params"]
    if j["type"] == "reel":
        if j["cover"]:
            cover = j["cover"].name
            try:
                w, h = image_size(j["cover"])
                vertical = abs(w / h - 9 / 16) < 0.02
                how = ("" if vertical else ", whole image on a blurred background" if j["cover_fit"] == "blur"
                       else ", centre-cropped")
                cover += f" ({w}x{h} -> 1080x1920{how}, via photo hosting)"
            except (ValueError, ConfigError, OSError):
                pass
            if settings is not None and not storage.configured(settings):
                cover += f"  - SKIPPED: photo hosting not set up, Instagram will pick a frame ({storage.setup_hint(settings).split('. ', 1)[1]})"
        else:
            cover = p.get("cover_url") or (f"frame at {p['thumb_offset']} ms" if "thumb_offset" in p else "Instagram's default frame")
        lines += [f"  cover:     {cover}", f"  AI label:  {'yes' if p.get('is_ai_generated') else 'no'}"]
    elif j["ai_label"]:
        lines.append("  AI label:  not available through the API for this type (Reels only)")
    return "\n".join(lines)


# --------------------------------------------------------------------------- upload
class _ProgressFile:
    """File wrapper that reports upload progress and gives requests a length."""

    def __init__(self, path: Path, reporter: Reporter, label: str):
        self.f = open(path, "rb")
        self.size = path.stat().st_size
        self.sent, self.last, self.reporter, self.label = 0, -1, reporter, label

    def __len__(self):
        return self.size

    def read(self, n=-1):
        chunk = self.f.read(n if n and n > 0 else 1024 * 1024)
        self.sent += len(chunk)
        pct = int(self.sent * 100 / self.size) if self.size else 100
        if pct != self.last and pct < 100:
            self.reporter.progress(self.label, pct)
            self.last = pct
        return chunk

    def close(self):
        self.f.close()


def _create(ctx, params, reporter, what="Create post") -> dict:
    return _retry(lambda: _call("POST", f"{ctx['api']}/{ctx['id']}/media",
                                data={**params, "access_token": ctx["token"]}), what, reporter)


UPLOAD_ATTEMPTS = 3


def _create_video(ctx, params, video: Path, reporter, label="Uploading") -> str:
    """Resumable upload: create the container, then send the file straight from disk.

    Instagram's upload server sometimes rejects a good file ("Request processing failed"). A container
    whose upload failed can't be reused reliably, so each retry starts with a fresh container."""
    for attempt in range(1, UPLOAD_ATTEMPTS + 1):
        container = _create(ctx, {**params, "upload_type": "resumable"}, reporter)
        cid = container["id"]
        uri = container.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{ctx['api'].rsplit('/', 1)[1]}/{cid}"
        pf = _ProgressFile(video, reporter, label)
        try:
            res = _call("POST", uri, body=pf, timeout=(15, 600), headers={
                "Authorization": f"OAuth {ctx['token']}", "offset": "0", "file_size": str(pf.size)})
            if isinstance(res, dict) and res.get("success") is False:
                raise ApiError(f"Upload failed: {res.get('message', res)}", transient=True)
        except ApiError as e:
            if attempt == UPLOAD_ATTEMPTS or e.code in LIMIT_CODES:
                raise
            wait = 10 * attempt
            reporter.info(f"  Upload attempt {attempt} failed ({e}); starting a fresh upload in {wait}s...")
            time.sleep(wait)
            continue
        finally:
            pf.close()
        reporter.progress(label, 100)
        return cid
    raise AssertionError("unreachable")


def _wait(ctx, cid, reporter):
    start = time.time()
    while True:
        st = _retry(lambda: _call("GET", f"{ctx['api']}/{cid}", params={"fields": "status_code,status",
                                                                        "access_token": ctx["token"]}),
                    "Status check", reporter)
        code = st.get("status_code")
        if code in ("FINISHED", "PUBLISHED"):
            return
        if code in ("ERROR", "EXPIRED"):
            raise ApiError(f"Instagram could not process the media ({code}: {st.get('status', 'no details')})")
        if time.time() - start > PROCESS_TIMEOUT:
            raise ApiError("Instagram is still processing after 20 minutes; try again later.")
        time.sleep(3)


def _child(ctx, f: Path, url: str | None, alt: str | None, reporter, n: int, total: int) -> str:
    if url:
        params = {"image_url": url, "is_carousel_item": "true"}
        if alt:
            params["alt_text"] = alt
        cid = _create(ctx, params, reporter, f"Carousel item {n}")["id"]
    else:
        cid = _create_video(ctx, {"media_type": "VIDEO", "is_carousel_item": "true"}, f, reporter,
                            f"Uploading item {n}/{total}")
    _wait(ctx, cid, reporter)
    reporter.info(f"  item {n}/{total} ready: {f.name}")
    return cid


def _build(ctx, job, urls: dict[Path, str], reporter) -> str:
    """Create (and wait for) the container to publish; returns its id."""
    kind, p = job["type"], dict(job["params"])
    if kind == "reel":
        if job["cover"] in urls:
            p["cover_url"] = urls[job["cover"]]
        cid = _create_video(ctx, {**p, "media_type": "REELS"}, job["video"], reporter)
    elif kind == "story":
        f = job["files"][0]
        cid = (_create(ctx, {"media_type": "STORIES", "image_url": urls[f]}, reporter)["id"] if f in urls
               else _create_video(ctx, {"media_type": "STORIES"}, f, reporter))
    elif kind == "post":
        cid = _create(ctx, {**p, "image_url": urls[job["files"][0]]}, reporter)["id"]
    else:
        files, alts = job["files"], job["alt_text"]
        children = [_child(ctx, f, urls.get(f), alts[i] if i < len(alts) else None, reporter, i + 1, len(files))
                    for i, f in enumerate(files)]
        cid = _create(ctx, {**p, "media_type": "CAROUSEL", "children": ",".join(children)}, reporter)["id"]
    _wait(ctx, cid, reporter)
    reporter.info("  Processing... done")
    return cid


def _publish(ctx, cid, job, reporter, now=False) -> str:
    """Publish a ready container, first waiting for the item's publish time (unless now)."""
    when = job["publish_at"]
    if when and not now and when > _now():
        reporter.info(f"  Ready. Going live at {when.astimezone():%H:%M:%S}...")
        while (left := (when - _now()).total_seconds()) > 0:
            time.sleep(min(left, 15))
    return _call("POST", f"{ctx['api']}/{ctx['id']}/media_publish",
                 data={"creation_id": cid, "access_token": ctx["token"]})["id"]


def upload(ctx: dict, item: MediaItem, reporter: Reporter, now: bool = False) -> dict:
    job = load_job(item.path)
    kind = job["type"]
    reporter.info(f"\n▶ {item.name}  →  Instagram {kind} on @{ctx['username']} ({item.account.key})")
    reporter.info("  Files: " + ", ".join(f"{f.name} ({f.stat().st_size / 1_048_576:.1f} MB)" for f in job["files"]))
    try:
        with tempfile.TemporaryDirectory(prefix="ig-") as tmp:
            jpgs = {}
            for n, f in enumerate(job["images"], 1):
                jpgs[f] = prepare_image(f, Path(tmp) / f"{n:02d}-{f.stem}.jpg",
                                        "story" if kind == "story" else "feed", job["fit"])
            cover_only = bool(job["cover"]) and not jpgs
            if kind == "reel" and not job["cover"] and not {"cover_url", "thumb_offset"} & job["params"].keys():
                reporter.info("  Cover: none (no cover.jpg or thumbnail.jpg in the folder); Instagram picks a frame.")

            def skip_cover(why):
                reporter.info(f"  Cover {job['cover'].name} skipped ({why}); Instagram picks a frame instead.")

            if job["cover"]:
                if not storage.configured(ctx["settings"]):
                    skip_cover("photo hosting not set up")
                else:
                    try:
                        jpgs[job["cover"]] = prepare_cover(job["cover"], Path(tmp) / "cover.jpg", job["cover_fit"])
                        reporter.info(f"  Cover: {job['cover'].name}")
                    except (subprocess.CalledProcessError, ValueError, OSError) as e:
                        skip_cover(f"could not read the image: {e}")
            with ExitStack() as stack:
                links = {}
                if jpgs:
                    # Photos can't be posted without hosting, so a Drive problem fails them. A Reel only
                    # loses its custom cover: an expired Drive login must never stop a video going out.
                    try:
                        store = storage.DriveHost.from_settings(ctx["settings"])
                        reporter.info(f"  Sharing {len(jpgs)} image(s) from Google Drive for Instagram to fetch...")
                        links = dict(zip(jpgs, stack.enter_context(store.hosted(list(jpgs.values())))))
                    except (storage.StorageError, ConfigError) as e:
                        if not cover_only:
                            raise
                        skip_cover(f"Google Drive: {e}")
                cid = _build(ctx, job, links, reporter)
                media_id = _publish(ctx, cid, job, reporter, now)
            if links:
                reporter.info("  Temporary images deleted from Google Drive")
    except ApiError as e:
        raise UploadError(str(e), limit_reached=e.code in LIMIT_CODES or "limit" in str(e).lower()) from None
    except (storage.StorageError, ConfigError) as e:
        raise UploadError(f"Photo hosting (Google Drive): {e}") from None
    except (subprocess.CalledProcessError, ValueError) as e:
        raise UploadError(f"Could not prepare the photo: {e}") from None
    try:
        url = _call("GET", f"{ctx['api']}/{media_id}", params={"fields": "permalink", "access_token": ctx["token"]}).get("permalink")
    except ApiError:
        url = None
    url = url or f"https://www.instagram.com/{ctx['username']}/"
    reporter.info(f"  ✓ Posted: {url}")
    receipt = {"media_id": media_id, "url": url, "type": kind, "account": item.account.name,
               "username": ctx["username"], "posted_at": datetime.now().isoformat(timespec="seconds")}
    item.receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return receipt
