"""Temporary public hosting for photos, on Cloudflare R2.

Instagram's API takes photos only as a public URL (videos can be sent directly). To post a photo,
the uploader puts it in your R2 bucket under ig-temp/<random>/, hands Instagram the public link,
and deletes it as soon as the post is published (or has failed). Settings come from .env:

    R2_ACCOUNT_ID          Cloudflare account id (or R2_ENDPOINT for a custom/EU endpoint)
    R2_ACCESS_KEY_ID       R2 API token: access key id
    R2_SECRET_ACCESS_KEY   R2 API token: secret access key
    R2_BUCKET              bucket name
    R2_PUBLIC_URL          the bucket's public base URL, e.g. https://pub-xxxx.r2.dev

R2 speaks the S3 API; requests are signed with AWS Signature Version 4 (implemented here, so no
extra dependency).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import mimetypes
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
from urllib.parse import quote, urlsplit

import requests

from .config import ConfigError, Settings

log = logging.getLogger("social_uploader")

PREFIX = "ig-temp"
REQUIRED = ("R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET", "R2_PUBLIC_URL")
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
TIMEOUT = (15, 120)


class StorageError(Exception):
    pass


# --------------------------------------------------------------------------- SigV4
def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sign_v4(method: str, url: str, headers: dict, payload_hash: str, access_key: str, secret_key: str,
            region: str = "auto", service: str = "s3", now: datetime | None = None) -> dict:
    """Headers for an AWS Signature Version 4 request. `url` must already be URI-encoded."""
    u = urlsplit(url)
    amz_date = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    date = amz_date[:8]
    h = {k.lower(): " ".join(str(v).split()) for k, v in headers.items()}
    h.update({"host": u.netloc, "x-amz-date": amz_date, "x-amz-content-sha256": payload_hash})
    names = sorted(h)
    query = "&".join(sorted(
        f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}"
        for k, _, v in (p.partition("=") for p in u.query.split("&") if p)))
    canonical = "\n".join([method, u.path or "/", query, "".join(f"{n}:{h[n]}\n" for n in names),
                           ";".join(names), payload_hash])
    scope = f"{date}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = _hmac(_hmac(_hmac(_hmac(("AWS4" + secret_key).encode(), date), region), service), "aws4_request")
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    h["authorization"] = (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope},"
                          f"SignedHeaders={';'.join(names)},Signature={signature}")
    del h["host"]  # requests sets it
    return h


# --------------------------------------------------------------------------- R2
def missing(settings: Settings) -> list[str]:
    need = list(REQUIRED) + ([] if _opt(settings, "R2_ENDPOINT") else ["R2_ACCOUNT_ID"])
    return [v for v in need if not _opt(settings, v)]


def configured(settings: Settings) -> bool:
    return not missing(settings)


def _opt(settings: Settings, var: str) -> str:
    try:
        return settings.secret(var)
    except ConfigError:
        return ""


@dataclass
class R2:
    endpoint: str
    bucket: str
    access_key: str
    secret_key: str
    public_url: str

    @classmethod
    def from_settings(cls, settings: Settings) -> "R2":
        gaps = missing(settings)
        if gaps:
            raise ConfigError("Photo posts, carousels with photos and photo stories need photo hosting. "
                              f"Set {', '.join(gaps)} in .env (docs/instagram.md, 'Photo hosting').")
        endpoint = _opt(settings, "R2_ENDPOINT") or f"https://{settings.secret('R2_ACCOUNT_ID')}.r2.cloudflarestorage.com"
        return cls(endpoint.rstrip("/"), settings.secret("R2_BUCKET"), settings.secret("R2_ACCESS_KEY_ID"),
                   settings.secret("R2_SECRET_ACCESS_KEY"), settings.secret("R2_PUBLIC_URL").rstrip("/"))

    def _url(self, key: str) -> str:
        return f"{self.endpoint}/{quote(self.bucket, safe='')}/{quote(key, safe='/-_.~')}"

    def _send(self, method: str, key: str, body: bytes = b"", content_type: str | None = None) -> requests.Response:
        url = self._url(key)
        headers = {"content-type": content_type} if content_type else {}
        payload_hash = hashlib.sha256(body).hexdigest() if body else EMPTY_SHA256
        signed = sign_v4(method, url, headers, payload_hash, self.access_key, self.secret_key)
        try:
            r = requests.request(method, url, data=body or None, headers=signed, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise StorageError(f"Network error talking to R2 ({type(e).__name__})") from None
        if r.status_code >= 300 and not (method == "DELETE" and r.status_code == 404):
            code = re.search(r"<Code>(.*?)</Code>", r.text or "")
            msg = re.search(r"<Message>(.*?)</Message>", r.text or "")
            raise StorageError(f"R2 {method} failed ({r.status_code} {code.group(1) if code else r.reason}"
                               f"{': ' + msg.group(1) if msg else ''})")
        return r

    def put(self, path: Path, name: str | None = None) -> tuple[str, str]:
        """Upload a file; returns (key, public URL)."""
        safe = re.sub(r"[^A-Za-z0-9._-]", "-", name or path.name)
        key = f"{PREFIX}/{uuid.uuid4().hex}/{safe}"
        ctype = mimetypes.guess_type(safe)[0] or "application/octet-stream"
        self._send("PUT", key, path.read_bytes(), ctype)
        return key, f"{self.public_url}/{quote(key, safe='/-_.~')}"

    def delete(self, key: str) -> None:
        self._send("DELETE", key)

    @contextmanager
    def hosted(self, files: list[Path]) -> Iterator[list[str]]:
        """Public URLs for files for the duration of the block; removed afterwards, even on errors."""
        keys: list[str] = []
        try:
            urls = []
            for f in files:
                key, url = self.put(f)
                keys.append(key)
                urls.append(url)
            yield urls
        finally:
            for key in keys:
                try:
                    self.delete(key)
                except StorageError as e:
                    log.warning("could not delete %s from R2: %s", key, e)

    def self_test(self) -> str:
        """Upload a tiny file, read it back through the public URL, delete it."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / "probe.txt"
            token = uuid.uuid4().hex
            probe.write_text(token, encoding="utf-8")
            key, url = self.put(probe)
            try:
                try:
                    r = requests.get(url, timeout=TIMEOUT)
                except requests.RequestException as e:
                    raise StorageError(f"uploaded, but the public URL can't be reached ({type(e).__name__})") from None
                if r.status_code != 200 or r.text != token:
                    raise StorageError(f"uploaded, but the public URL returned {r.status_code}: "
                                       "turn on public access for the bucket and check R2_PUBLIC_URL")
            finally:
                self.delete(key)
        return f"bucket {self.bucket} works: upload, public link and delete OK"


def status(settings: Settings, online: bool = False) -> str:
    gaps = missing(settings)
    if gaps:
        return f"not set up ({', '.join(gaps)} missing in .env) - needed only for photos"
    if not online:
        return f"configured (bucket {settings.secret('R2_BUCKET')})"
    try:
        return R2.from_settings(settings).self_test()
    except StorageError as e:
        return f"problem: {e}"
