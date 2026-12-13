"""Temporary public hosting for photos, on your Google Drive.

Instagram's API takes photos only as a public URL (videos are sent directly). To post a photo, the
uploader puts it in a folder of your Drive, shares that one file as "anyone with the link can view",
hands Instagram the direct-download link, and deletes the file as soon as the post is published
(or has failed).

Access uses the drive.file scope: the uploader can see and change only the files it created itself,
nothing else in your Drive. Login once with `uploader login drive`; it uses the same Google Cloud
OAuth client as YouTube (YOUTUBE_CLIENT_SECRET_FILE), and needs the Google Drive API enabled there.

Optional .env settings:
    GOOGLE_DRIVE_TOKEN_FILE   default secrets/google/drive.token.json
    GOOGLE_DRIVE_FOLDER       default "Social Uploader - temporary photos"
    GOOGLE_DRIVE_PUBLIC_URL   link format Instagram downloads from; {id} = file id
"""

from __future__ import annotations

import logging
import re
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import requests

from .config import ConfigError, Settings

log = logging.getLogger("social_uploader")

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
DEFAULT_FOLDER = "Social Uploader - temporary photos"
DEFAULT_PUBLIC_URL = "https://drive.usercontent.google.com/download?id={id}&export=view"
FOLDER_MIME = "application/vnd.google-apps.folder"
ENABLE_API_URL = "https://console.cloud.google.com/apis/library/drive.googleapis.com"
TIMEOUT = (15, 60)


class StorageError(Exception):
    pass


def _opt(settings: Settings, var: str, default: str = "") -> str:
    try:
        return settings.secret(var)
    except ConfigError:
        return default


def token_file(settings: Settings) -> Path:
    return settings.path(_opt(settings, "GOOGLE_DRIVE_TOKEN_FILE") or settings.secrets_dir / "google" / "drive.token.json")


def configured(settings: Settings) -> bool:
    return token_file(settings).exists()


def setup_hint(settings: Settings) -> str:
    return ("Photo posts, carousels with photos and photo stories need photo hosting on Google Drive. "
            "Run:  uploader.bat login drive   (docs/instagram.md, 'Photo hosting').")


def _explain(e: Exception) -> str:
    """Readable text for a Google API error, without request URLs or tokens."""
    content = getattr(e, "content", b"") or b""
    text = content.decode("utf-8", "replace") if isinstance(content, bytes) else str(content)
    if "accessNotConfigured" in text or "has not been used in project" in text or "SERVICE_DISABLED" in text:
        return f"the Google Drive API is not enabled for your Google Cloud project. Enable it at {ENABLE_API_URL}, wait a minute, retry"
    status = getattr(getattr(e, "resp", None), "status", None)
    reason = getattr(e, "reason", None) or type(e).__name__
    return f"Google Drive error {status}: {reason}" if status else f"Google Drive error: {reason}"


def _drive_service(settings: Settings, interactive: bool = False):
    """An authorised Drive v3 client (separate function so tests can replace it)."""
    try:
        from google.auth.exceptions import RefreshError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError:
        raise ConfigError("Google libraries missing. Run:  .venv\\Scripts\\python.exe -m pip install -r requirements.txt") from None
    path = token_file(settings)
    creds = Credentials.from_authorized_user_file(str(path), SCOPES) if path.exists() else None
    if not creds or not creds.valid:
        refreshed = False
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                refreshed = True
            except RefreshError:
                if not interactive:
                    raise ConfigError("The Google Drive login has expired. Run:  uploader.bat login drive") from None
        if not refreshed:
            if not interactive:
                raise ConfigError(setup_hint(settings))
            if not settings.youtube_client_secret.exists():
                raise ConfigError(f"Google OAuth client not found at {settings.youtube_client_secret} "
                                  "(the same client_secret.json YouTube uses; docs/youtube.md step 1).")
            flow = InstalledAppFlow.from_client_secrets_file(str(settings.youtube_client_secret), SCOPES)
            creds = flow.run_local_server(port=0, prompt="consent")  # the user logs in in their browser
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(creds.to_json(), encoding="utf-8")
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _media(path: Path, mimetype: str):
    """Upload body from memory (photos are small), so no file handle stays open on Windows."""
    import io
    from googleapiclient.http import MediaIoBaseUpload
    return MediaIoBaseUpload(io.BytesIO(path.read_bytes()), mimetype=mimetype, resumable=False)


class DriveHost:
    def __init__(self, service, folder_name: str, public_url: str):
        self.svc = service
        self.folder_name = folder_name
        self.public_url = public_url
        self._folder_id: str | None = None

    @classmethod
    def from_settings(cls, settings: Settings, interactive: bool = False) -> "DriveHost":
        return cls(_drive_service(settings, interactive),
                   _opt(settings, "GOOGLE_DRIVE_FOLDER", DEFAULT_FOLDER),
                   _opt(settings, "GOOGLE_DRIVE_PUBLIC_URL", DEFAULT_PUBLIC_URL))

    def _run(self, request):
        try:
            return request.execute(num_retries=3)
        except Exception as e:  # noqa: BLE001 - HttpError, transport errors
            raise StorageError(_explain(e)) from None

    def email(self) -> str:
        about = self._run(self.svc.about().get(fields="user(emailAddress)"))
        return (about.get("user") or {}).get("emailAddress", "?")

    def folder_id(self) -> str:
        """The uploader's folder in My Drive (created on first use)."""
        if self._folder_id:
            return self._folder_id
        name = self.folder_name.replace("\\", "\\\\").replace("'", "\\'")
        found = self._run(self.svc.files().list(
            q=f"name = '{name}' and mimeType = '{FOLDER_MIME}' and trashed = false",
            spaces="drive", fields="files(id)", pageSize=1)).get("files", [])
        if found:
            self._folder_id = found[0]["id"]
        else:
            self._folder_id = self._run(self.svc.files().create(
                body={"name": self.folder_name, "mimeType": FOLDER_MIME}, fields="id"))["id"]
        return self._folder_id

    def put(self, path: Path, mimetype: str = "image/jpeg") -> tuple[str, str]:
        """Upload a file and share it by link; returns (file id, public URL)."""
        safe = re.sub(r"[^A-Za-z0-9._-]", "-", path.name)
        created = self._run(self.svc.files().create(
            body={"name": f"{uuid.uuid4().hex[:12]}-{safe}", "parents": [self.folder_id()]},
            media_body=_media(path, mimetype), fields="id"))
        fid = created["id"]
        try:
            self._run(self.svc.permissions().create(fileId=fid, body={"type": "anyone", "role": "reader"}, fields="id"))
        except StorageError:
            self.delete(fid)
            raise
        return fid, self.public_url.format(id=fid)

    def delete(self, fid: str) -> None:
        try:
            self._run(self.svc.files().delete(fileId=fid))
        except StorageError as e:
            log.warning("could not delete temporary Drive file %s: %s", fid, e)

    @contextmanager
    def hosted(self, files: list[Path]) -> Iterator[list[str]]:
        """Public URLs for files for the duration of the block; files deleted afterwards, even on errors."""
        ids: list[str] = []
        try:
            urls = []
            for f in files:
                fid, url = self.put(f)
                ids.append(fid)
                urls.append(url)
            yield urls
        finally:
            for fid in ids:
                self.delete(fid)

    def self_test(self) -> str:
        """Upload a tiny JPEG, download it through its public link as Instagram would, delete it."""
        from .media import ffmpeg_exe
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / "probe.jpg"
            subprocess.run([ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=gray:s=64x64",
                            "-frames:v", "1", str(probe)], check=True)
            fid, url = self.put(probe)
            try:
                try:
                    r = requests.get(url, timeout=TIMEOUT)  # no cookies or login, like Instagram's fetcher
                except requests.RequestException as e:
                    raise StorageError(f"uploaded, but the public link can't be reached ({type(e).__name__})") from None
                if r.status_code != 200 or r.content != probe.read_bytes():
                    raise StorageError(f"uploaded, but the public link returned {r.status_code} "
                                       f"({r.headers.get('Content-Type', '?')}) instead of the photo")
            finally:
                self.delete(fid)
        return f"Drive of {self.email()} works: upload, public link and delete OK"


def login(settings: Settings) -> str:
    """Browser login (once); returns the Google account's email."""
    host = DriveHost.from_settings(settings, interactive=True)
    return host.email()


def status(settings: Settings, online: bool = False) -> str:
    if not configured(settings):
        return "not set up (run: uploader.bat login drive) - needed only for photos"
    if not online:
        return "logged in"
    try:
        return DriveHost.from_settings(settings).self_test()
    except (StorageError, ConfigError) as e:
        return f"problem: {e}"
