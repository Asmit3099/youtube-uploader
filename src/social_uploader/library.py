"""Media library: one queue per platform and account.

    <media_root>/<platform>/<account>/pending/<item>/    waiting to be uploaded
    <media_root>/<platform>/<account>/uploaded/<item>/   done (moved here after a successful upload)

An item is a folder holding the media (a video, a photo, or several files for an Instagram
carousel) plus optional metadata.json, description.txt, instagram_caption.txt and thumbnail.
Staging the same video for several accounts hard-links it, so it takes no extra disk space.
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


INSTAGRAM_TYPES = ("reel", "post", "carousel", "story")


def _set_instagram_type(folder: Path, kind: str) -> None:
    meta_path = folder / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    meta.setdefault("instagram", {})["type"] = kind
    meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")


def _place(src: Path, dest: Path, copy: bool) -> None:
    if src.suffix.lower() in VIDEO_EXT:
        _link_or_copy(src, dest, copy)
    else:
        shutil.copy2(src, dest)


def stage(settings: Settings, sources: Path | str | list, accounts: list[Account], name: str | None = None,
          copy: bool = False, as_type: str | None = None, reel_seconds: int = 6) -> list[MediaItem]:
    """Put media into the pending queue of each account.

    One folder:  videos are hard-linked (or copied), other files copied, upload receipts left behind.
    One video:   placed in a new folder.
    One photo:   Instagram: kept as a photo post (or story with as_type="story").
                 YouTube, or as_type="reel": turned into a short vertical video (needs ffmpeg).
    Several photos/videos: an Instagram carousel, files numbered 01-, 02-, ... in the given order.
    as_type (Instagram): reel, post, carousel or story; written to metadata.json as instagram.type.
    """
    srcs = [Path(s).expanduser().resolve() for s in (sources if isinstance(sources, (list, tuple)) else [sources])]
    if not srcs:
        raise ConfigError("Nothing to stage.")
    for s in srcs:
        if not s.exists():
            raise ConfigError(f"Not found: {s}")
    if not accounts:
        raise ConfigError("Say which account(s) to stage for, e.g. instagram:rhea")
    if as_type and as_type not in INSTAGRAM_TYPES:
        raise ConfigError(f"--as must be one of {', '.join(INSTAGRAM_TYPES)}")
    multi = len(srcs) > 1
    if multi:
        bad = [s.name for s in srcs if s.is_dir() or s.suffix.lower() not in VIDEO_EXT | IMAGE_EXT]
        if bad:
            raise ConfigError(f"A carousel is made of photo and video files; not: {', '.join(bad)}")
        if as_type not in (None, "carousel"):
            raise ConfigError(f"Several files make a carousel, not a {as_type}.")
        if any(a.platform != "instagram" for a in accounts):
            raise ConfigError("Several files make an Instagram carousel; YouTube takes one video per item.")
    src = srcs[0]
    if not multi and not src.is_dir() and src.suffix.lower() not in VIDEO_EXT | IMAGE_EXT:
        raise ConfigError(f"{src.name}: not a folder, video or photo")
    if as_type == "carousel" and not multi and not src.is_dir():
        raise ConfigError("A carousel needs several files (or a folder holding them).")
    name = slug(name) if name else (src.name if src.is_dir() and not multi else slug(src.stem))
    staged = []
    for account in accounts:
        dest = _unique(settings.queue_dir(account, "pending") / name)
        dest.mkdir(parents=True)
        try:
            kind = as_type if account.platform == "instagram" else None
            if multi:
                for n, f in enumerate(srcs, 1):
                    _place(f, dest / f"{n:02d}-{slug(f.stem)}{f.suffix.lower()}", copy)
                kind = "carousel"
            elif src.is_dir():
                for f in sorted(src.iterdir()):
                    if f.is_file() and f.name not in RECEIPTS.values():
                        _place(f, dest / f.name, copy)
            elif src.suffix.lower() in VIDEO_EXT:
                _link_or_copy(src, dest / src.name, copy)
            elif account.platform == "youtube" or kind == "reel":
                from .media import image_to_reel
                image_to_reel(src, dest / "reel.mp4", seconds=reel_seconds)
                shutil.copy2(src, dest / f"source{src.suffix.lower()}")
            else:
                shutil.copy2(src, dest / src.name)
                kind = kind or "post"
            if kind:
                _set_instagram_type(dest, kind)
        except Exception:
            shutil.rmtree(dest, ignore_errors=True)
            raise
        staged.append(MediaItem(account, "pending", dest))
    return staged
