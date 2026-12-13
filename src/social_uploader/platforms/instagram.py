"""Instagram Reels uploads (Instagram Platform API).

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
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from ..config import Account, ConfigError, Settings
from ..library import MediaItem
from .base import Reporter, UploadError

NAME = "instagram"
RECEIPT = "instagram.json"
CAPTION_FILE = "instagram_caption.txt"
VIDEO_EXT = {".mp4", ".mov"}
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
            return {"username": a["username"], "id": a["id"], "token": token, "api": api, "mode": mode}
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


def load_job(folder: Path) -> dict:
    meta_path = folder / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    ig = meta.get("instagram") or {}

    if meta.get("video"):
        video = folder / meta["video"]
    else:
        files = sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXT)
        video = files[0] if files else None
    if not video or not video.exists():
        raise ValueError(f"No .mp4 or .mov video found in {folder.name} (Instagram accepts only these)")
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
    if ig.get("is_ai_generated", meta.get("contains_synthetic_media", False)):
        params["is_ai_generated"] = "true"

    return {
        "folder": folder, "video": video, "caption": caption, "caption_source": source,
        "hashtags": len(hashtags),
        "publish_at": _parse_time(ig["publish_at"] if "publish_at" in ig else meta.get("publish_at")),
        "params": params,
    }


def is_due(item: MediaItem) -> bool:
    """The Instagram API can't schedule: an item is posted only once its publish time has come."""
    p = load_job(item.path)["publish_at"]
    return p is None or p <= _now()


def describe(item: MediaItem) -> str:
    j = load_job(item.path)
    first = j["caption"].splitlines()[0] if j["caption"] else "(empty)"
    when = "now" if j["publish_at"] is None else j["publish_at"].isoformat()
    if j["publish_at"] and j["publish_at"] > _now():
        when += "  (not due yet - skipped until then)"
    p = j["params"]
    cover = p.get("cover_url") or (f"frame at {p['thumb_offset']} ms" if "thumb_offset" in p else "Instagram's default frame")
    return "\n".join([
        f"  video:     {j['video'].name} ({j['video'].stat().st_size / 1_048_576:.1f} MB)",
        f"  caption:   {first[:80]}{'...' if len(first) > 80 else ''}",
        f"             {len(j['caption'])} chars, {j['hashtags']} hashtags, from {j['caption_source']}",
        f"  post at:   {when}",
        f"  cover:     {cover}",
        f"  AI label:  {'yes' if p.get('is_ai_generated') else 'no'}",
    ])


# --------------------------------------------------------------------------- upload
class _ProgressFile:
    """File wrapper that reports upload progress and gives requests a length."""

    def __init__(self, path: Path, reporter: Reporter):
        self.f = open(path, "rb")
        self.size = path.stat().st_size
        self.sent, self.last, self.reporter = 0, -1, reporter

    def __len__(self):
        return self.size

    def read(self, n=-1):
        chunk = self.f.read(n if n and n > 0 else 1024 * 1024)
        self.sent += len(chunk)
        pct = int(self.sent * 100 / self.size) if self.size else 100
        if pct != self.last and pct < 100:
            self.reporter.progress("Uploading", pct)
            self.last = pct
        return chunk

    def close(self):
        self.f.close()


def upload(ctx: dict, item: MediaItem, reporter: Reporter) -> dict:
    job = load_job(item.path)
    v, api, token = job["video"], ctx["api"], ctx["token"]
    reporter.info(f"\n▶ {item.name}  →  Instagram Reel on @{ctx['username']} ({item.account.key})")
    reporter.info(f"  File: {v.name} ({v.stat().st_size / 1_048_576:.1f} MB)")
    try:
        container = _retry(lambda: _call("POST", f"{api}/{ctx['id']}/media",
                                         data={**job["params"], "access_token": token}), "Create post", reporter)
        cid = container["id"]
        uri = container.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{api.rsplit('/', 1)[1]}/{cid}"

        def send():
            pf = _ProgressFile(v, reporter)
            try:
                return _call("POST", uri, body=pf, timeout=(15, 600), headers={
                    "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(pf.size)})
            finally:
                pf.close()
        res = _retry(send, "Upload", reporter)
        reporter.progress("Uploading", 100)
        if isinstance(res, dict) and res.get("success") is False:
            raise ApiError(f"Upload failed: {res.get('message', res)}")

        start = time.time()
        while True:
            st = _retry(lambda: _call("GET", f"{api}/{cid}", params={"fields": "status_code,status",
                                                                    "access_token": token}), "Status check", reporter)
            code = st.get("status_code")
            if code == "FINISHED":
                break
            if code in ("ERROR", "EXPIRED"):
                raise ApiError(f"Instagram could not process the video ({code}: {st.get('status', 'no details')})")
            if time.time() - start > PROCESS_TIMEOUT:
                raise ApiError("Instagram is still processing the video after 20 minutes; try again later.")
            time.sleep(5)
        reporter.info("  Processing... done")

        media_id = _call("POST", f"{api}/{ctx['id']}/media_publish",
                         data={"creation_id": cid, "access_token": token})["id"]
    except ApiError as e:
        raise UploadError(str(e), limit_reached=e.code in LIMIT_CODES or "limit" in str(e).lower()) from None
    try:
        url = _call("GET", f"{api}/{media_id}", params={"fields": "permalink", "access_token": token}).get("permalink")
    except ApiError:
        url = None
    url = url or f"https://www.instagram.com/{ctx['username']}/"
    reporter.info(f"  ✓ Posted: {url}")
    receipt = {"media_id": media_id, "url": url, "account": item.account.name, "username": ctx["username"],
               "posted_at": datetime.now().isoformat(timespec="seconds")}
    item.receipt_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    return receipt
