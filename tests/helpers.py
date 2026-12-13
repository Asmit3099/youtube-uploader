"""Test helpers: a throw-away project folder and a fake Meta Graph API server."""

from __future__ import annotations

import hashlib
import json
import shutil
import urllib.request
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from social_uploader import config  # noqa: E402

UNIFIED = "EAAunified-TEST-SECRET"
IGLOGIN = "IGAAsolo-TEST-SECRET"

ACCOUNTS_TOML = """
[defaults]
youtube = "coach"
instagram = "rhea"

[youtube.coach]
channel = "Coach TV"
token_file = "secrets/youtube/coach.token.json"

[youtube.second]
label = "Second"

[instagram.rhea]
username = "rhea_ig"
token_env = "INSTAGRAM_TOKEN_MAIN"

[instagram.coach]
username = "coach_ig"
token_env = "INSTAGRAM_TOKEN_MAIN"

[instagram.solo]
username = "solo_ig"
token_env = "INSTAGRAM_TOKEN_SOLO"
"""


class ProjectCase(unittest.TestCase):
    """Creates a temporary project root with .env, accounts.toml and empty queues."""

    env_extra = ""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="uploader-test-"))
        (self.root / "config").mkdir()
        (self.root / "config" / "accounts.toml").write_text(ACCOUNTS_TOML, encoding="utf-8")
        (self.root / ".env").write_text(
            f"INSTAGRAM_TOKEN_MAIN={UNIFIED}\nINSTAGRAM_TOKEN_SOLO={IGLOGIN}\n{self.env_extra}", encoding="utf-8")
        self.settings = config.load_settings(root=self.root)
        from social_uploader import library
        library.ensure_queues(self.settings)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def make_item(self, target: str, name: str, meta: dict | None = None, caption: str | None = None,
                  video: str = "clip.mp4", size: int = 4096, status: str = "pending") -> Path:
        account = self.settings.resolve(target)
        d = self.settings.queue_dir(account, status) / name
        d.mkdir(parents=True)
        (d / video).write_bytes(b"\0" * size)
        (d / "metadata.json").write_text(json.dumps(meta or {"title": name}), encoding="utf-8")
        if caption is not None:
            (d / "instagram_caption.txt").write_text(caption, encoding="utf-8")
        return d


class FakeGraph:
    """Minimal fake of graph.facebook.com + graph.instagram.com + rupload for Reels publishing."""

    def __init__(self):
        self.posts: list[tuple[str, str]] = []      # (host, ig id)
        self.creates: list[dict] = []
        self.uploads: list[dict] = []
        self.limit_for: set[str] = set()            # ig ids whose publish hits the daily limit
        self.fail_status_for: set[str] = set()      # ig ids whose processing ends in ERROR
        self.transient_create = 0                   # number of 500s to return before creating
        self.fetched: list[dict] = []               # photos Instagram downloaded from image_url
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                tok, path = q.get("access_token"), u.path
                if path == "/ig/v27.0/me":
                    if tok == IGLOGIN:
                        return self.send(200, {"user_id": "999", "username": "solo_ig"})
                    return self.send(400, {"error": {"message": "Cannot parse access token", "code": 190}})
                if path == "/ig/refresh_access_token":
                    return self.send(200, {"access_token": IGLOGIN + "-renewed", "expires_in": 5184000})
                if path == "/fb/v27.0/me/assigned_instagram_accounts":
                    if tok != UNIFIED:
                        return self.send(400, {"error": {"message": "nonexisting field", "code": 100}})
                    if q.get("after") == "p2":
                        return self.send(200, {"data": [{"id": "C1", "username": "coach_ig"}]})
                    nxt = f"{fake.base}/fb/v27.0/me/assigned_instagram_accounts?after=p2&access_token={tok}"
                    return self.send(200, {"data": [{"id": "R1", "username": "rhea_ig"}], "paging": {"next": nxt}})
                if path == "/fb/v27.0/me/accounts":
                    return self.send(200, {"data": []})
                if path.endswith("/content_publishing_limit"):
                    return self.send(200, {"data": [{"quota_usage": 3, "config": {"quota_total": 100}}]})
                if "/CONT_" in path:
                    igid = path.rsplit("_", 1)[1]
                    if igid in fake.fail_status_for:
                        return self.send(200, {"status_code": "ERROR", "status": "2207026"})
                    return self.send(200, {"status_code": "FINISHED"})
                if "/MEDIA_" in path:
                    return self.send(200, {"permalink": f"https://www.instagram.com/reel/{path.rsplit('/', 1)[1]}/"})
                self.send(404, {"error": {"message": f"unknown {path}"}})

            def do_POST(self):
                u = urlparse(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if u.path.startswith("/rupload/"):
                    fake.uploads.append({"bytes": len(body), "offset": self.headers.get("offset"),
                                         "file_size": self.headers.get("file_size"),
                                         "auth": self.headers.get("Authorization")})
                    return self.send(200, {"success": True})
                f = {k: v[0] for k, v in parse_qs(body.decode()).items()}
                host, rest = u.path.split("/v27.0/", 1)
                igid, action = rest.split("/")
                if action == "media":
                    if "image_url" in f:  # like Instagram: download the photo now, fail if it isn't public
                        try:
                            data = urllib.request.urlopen(f["image_url"], timeout=10).read()
                        except Exception:
                            return self.send(400, {"error": {"message": "Media download has failed.", "code": 9004}})
                        fake.fetched.append({"url": f["image_url"], "bytes": len(data), "jpeg": data[:3] == b"\xff\xd8\xff"})
                    if fake.transient_create:
                        fake.transient_create -= 1
                        return self.send(500, {"error": {"message": "temporary", "is_transient": True, "code": 2}})
                    fake.creates.append({"host": host, "igid": igid, **f})
                    cid = f"CONT_{len(fake.creates)}_{igid}"
                    return self.send(200, {"id": cid, "uri": f"{fake.base}/rupload/{cid}"})
                if action == "media_publish":
                    if igid in fake.limit_for:
                        return self.send(400, {"error": {"message": "Application request limit reached", "code": 4}})
                    fake.posts.append((host, igid))
                    return self.send(200, {"id": f"MEDIA_{igid}_{len(fake.posts)}"})
                self.send(404, {"error": {"message": "unknown"}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def env(self) -> str:
        return f"META_GRAPH_FACEBOOK_URL={self.base}/fb\nMETA_GRAPH_INSTAGRAM_URL={self.base}/ig\n"

    def close(self):
        self.server.shutdown()


class FakeR2:
    """Fake Cloudflare R2: signed PUT/DELETE on /bucket/<key>, public GET on /public/<key>."""

    ACCESS_KEY = "R2TESTKEY"

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.puts: list[str] = []
        self.deletes: list[str] = []
        self.fail_puts = False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, body=b"", ctype="application/xml"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def authorized(self, body=b""):
                auth = self.headers.get("Authorization", "")
                ok = (auth.startswith(f"AWS4-HMAC-SHA256 Credential={fake.ACCESS_KEY}/") and "/auto/s3/aws4_request" in auth
                      and self.headers.get("x-amz-content-sha256") == hashlib.sha256(body).hexdigest())
                if not ok:
                    self.reply(403, b"<Error><Code>SignatureDoesNotMatch</Code><Message>bad</Message></Error>")
                return ok

            def do_PUT(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                if not self.authorized(body):
                    return
                if fake.fail_puts:
                    return self.reply(507, b"<Error><Code>InternalError</Code></Error>")
                key = self.path.split("/", 2)[2]
                fake.objects[key] = body
                fake.puts.append(key)
                self.reply(200)

            def do_DELETE(self):
                if not self.authorized():
                    return
                key = self.path.split("/", 2)[2]
                fake.objects.pop(key, None)
                fake.deletes.append(key)
                self.reply(204)

            def do_GET(self):
                key = self.path.split("/", 2)[2]
                if self.path.startswith("/public/") and key in fake.objects:
                    return self.reply(200, fake.objects[key], "application/octet-stream")
                self.reply(404, b"not found", "text/plain")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def env(self) -> str:
        return (f"R2_ENDPOINT={self.base}\nR2_ACCESS_KEY_ID={self.ACCESS_KEY}\nR2_SECRET_ACCESS_KEY=secret\n"
                f"R2_BUCKET=bucket\nR2_PUBLIC_URL={self.base}/public\n")

    def close(self):
        self.server.shutdown()


def make_image(path: Path, w: int, h: int, color: str = "red") -> Path:
    """A real image file, drawn by ffmpeg."""
    import subprocess
    from social_uploader.media import ffmpeg_exe
    subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={color}:s={w}x{h}",
                    "-frames:v", "1", str(path)], check=True)
    return path
