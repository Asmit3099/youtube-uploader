"""Media library: one queue per platform and account.

    <media_root>/<platform>/<account>/pending/<item>/    waiting to be uploaded
    <media_root>/<platform>/<account>/uploaded/<item>/   done (moved here after a successful upload)

An item is a folder holding one video plus optional metadata.json, description.txt,
instagram_caption.txt and thumbnail. Staging the same video for several accounts
hard-links it, so it takes no extra disk space.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import STATUSES, Account, ConfigError, Settings

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
RECEIPTS = {"youtube": "uploaded.json", "instagram": "instagram.json"}
SIDECARS = {"metadata.json", "description.txt", "instagram_caption.txt"}


@dataclass(frozen=True)
class MediaItem:
    account: Account
    status: str
    path: Path

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def receipt_path(self) -> Path:
        return self.path / RECEIPTS[self.account.platform]

    @property
    def receipt(self) -> dict | None:
        try:
            data = json.loads(self.receipt_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None
        if "url" not in data and len(data) == 1:  # early multi-account Instagram format {username: receipt}
            data = next(iter(data.values()))
        return data

    @property
    def url(self) -> str | None:
        r = self.receipt
        return r.get("url") if r else None


def ensure_queues(settings: Settings) -> None:
    for account in settings.all_accounts():
        for status in STATUSES:
            settings.queue_dir(account, status).mkdir(parents=True, exist_ok=True)


def items(settings: Settings, account: Account, status: str | None = None) -> list[MediaItem]:
    out = []
    for st in ([status] if status else STATUSES):
        d = settings.queue_dir(account, st)
        if d.is_dir():
            out += [MediaItem(account, st, p) for p in sorted(d.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    return out


def find(settings: Settings, account: Account, name: str, status: str | None = "pending") -> MediaItem:
    """Find an item by exact folder name, else by a unique prefix (e.g. 'part-11' or 'seduction-03')."""
    pool = items(settings, account, status)
    exact = [i for i in pool if i.name.lower() == name.lower()]
    if exact:
        return exact[0]
    matches = [i for i in pool if i.name.lower().startswith(name.lower())]
    if len(matches) == 1:
        return matches[0]
    where = f"{status} " if status else ""
    if not matches:
        raise ConfigError(f"No {where}item '{name}' in {account.key}.")
    raise ConfigError(f"'{name}' matches several {where}items in {account.key}: "
                      + ", ".join(i.name for i in matches[:8]))


def item_for_path(settings: Settings, path: Path) -> MediaItem | None:
    """The queue item a folder path belongs to, if it is inside the media library."""
    try:
        rel = path.resolve().relative_to(settings.media_root.resolve())
    except ValueError:
        return None
    parts = rel.parts
    if len(parts) != 4 or parts[2] not in STATUSES:
        return None
    try:
        account = settings.account(parts[0], parts[1])
    except ConfigError:
        return None
    return MediaItem(account, parts[2], settings.media_root / rel)


def _unique(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return dest.with_name(f"{dest.name}-{stamp}")


def mark_uploaded(settings: Settings, item: MediaItem) -> MediaItem:
    """Move a pending item to the account's uploaded queue."""
    if item.status == "uploaded":
        return item
    dest = _unique(settings.queue_dir(item.account, "uploaded") / item.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(item.path), str(dest))
    return MediaItem(item.account, "uploaded", dest)


def _link_or_copy(src: Path, dest: Path, copy: bool) -> None:
    if not copy:
        try:
            os.link(src, dest)
            return
        except OSError:
            pass  # other drive or file system without hard links
    shutil.copy2(src, dest)


def slug(text: str) -> str:
    s = re.sub(r"[^\w\s-]", "", text).strip().lower()
    return re.sub(r"[\s_]+", "-", s)[:60].strip("-") or "item"


def stage(settings: Settings, source: Path, accounts: list[Account], name: str | None = None,
          copy: bool = False, reel_seconds: int = 6) -> list[MediaItem]:
    """Put a video folder, a video file or an image into the pending queue of each account.

    Folder: the video is hard-linked (or copied), metadata/description/caption/thumbnail are copied,
            and upload receipts are left behind.
    Video file: placed in a new folder.
    Image file: turned into a short vertical video (needs ffmpeg, see media.py).
    """
    source = Path(source).expanduser().resolve()
    if not source.exists():
        raise ConfigError(f"Not found: {source}")
    if not accounts:
        raise ConfigError("Say which account(s) to stage for, e.g. instagram:rhea")
    name = slug(name) if name else (source.name if source.is_dir() else slug(source.stem))
    staged = []
    for account in accounts:
        dest = _unique(settings.queue_dir(account, "pending") / name)
        dest.mkdir(parents=True)
        try:
            if source.is_dir():
                for f in sorted(source.iterdir()):
                    if not f.is_file() or f.name in RECEIPTS.values():
                        continue
                    if f.suffix.lower() in VIDEO_EXT:
                        _link_or_copy(f, dest / f.name, copy)
                    else:
                        shutil.copy2(f, dest / f.name)
            elif source.suffix.lower() in VIDEO_EXT:
                _link_or_copy(source, dest / source.name, copy)
            elif source.suffix.lower() in IMAGE_EXT:
                from .media import image_to_reel
                image_to_reel(source, dest / "reel.mp4", seconds=reel_seconds)
                shutil.copy2(source, dest / f"source{source.suffix.lower()}")
            else:
                raise ConfigError(f"{source.name}: not a folder, video or image")
        except Exception:
            shutil.rmtree(dest, ignore_errors=True)
            raise
        staged.append(MediaItem(account, "pending", dest))
    return staged
