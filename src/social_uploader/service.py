"""Use cases shared by the CLI, the interactive menu and the MCP server."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import library, platforms
from .logging_setup import record_upload
from .config import Account, ConfigError, Settings
from .library import MediaItem
from .platforms.base import Reporter, UploadError


@dataclass
class Result:
    item: str
    account: str
    url: str | None = None
    error: str | None = None
    skipped: str | None = None

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v is not None}


def overview(settings: Settings, online: bool = False) -> list[dict]:
    rows = []
    for a in settings.all_accounts():
        rows.append({
            "account": a.key,
            "handle": a.handle,
            "default": settings.defaults.get(a.platform) == a.name,
            "status": platforms.get(a.platform).status(settings, a, online),
            "pending": len(library.items(settings, a, "pending")),
            "uploaded": len(library.items(settings, a, "uploaded")),
        })
    return rows


def check(settings: Settings, item: MediaItem) -> str:
    """Dry-run description of one item; raises ValueError if it can't be uploaded."""
    p = platforms.get(item.account.platform)
    lines = [f"✓ {item.account.key} / {item.status} / {item.name}", p.describe(item, settings)]
    if item.url:
        lines.append(f"  uploaded:  {item.url}")
    return "\n".join(lines)


def resolve_items(settings: Settings, account: Account, names: list[str] | None) -> list[MediaItem]:
    if not names:
        return library.items(settings, account, "pending")
    return [library.find(settings, account, n, status=None) for n in names]


def upload_items(settings: Settings, account: Account, items: list[MediaItem], *, force: bool = False,
                 now: bool = False, interactive: bool = False, reporter: Reporter | None = None,
                 on_result=None) -> list[Result]:
    """Upload items to one account. Successful pending items move to the uploaded queue."""
    reporter = reporter or Reporter()
    p = platforms.get(account.platform)
    session = None
    results: list[Result] = []

    def done(r: Result):
        results.append(r)
        if on_result:
            on_result(r.as_dict())

    for item in items:
        if item.status == "uploaded" and not force:
            reporter.info(f"- skip (already uploaded): {item.name}  {item.url or ''}")
            done(Result(item.name, account.key, url=item.url, skipped="already uploaded"))
            continue
        if item.receipt and not force:
            moved = library.mark_uploaded(settings, item) if item.status == "pending" else item
            reporter.info(f"- skip (already uploaded{', moved to uploaded/' if moved is not item else ''}): {item.name}")
            done(Result(item.name, account.key, url=item.url, skipped="already uploaded"))
            continue
        try:
            if not now and not p.is_due(item):
                reporter.info(f"- not due yet: {item.name} (use --now to post anyway)")
                done(Result(item.name, account.key, skipped="not due yet"))
                continue
            p.describe(item, settings)  # validates metadata (and photo hosting) before connecting
        except (ValueError, OSError) as e:
            reporter.info(f"✗ {item.name}: {e}")
            done(Result(item.name, account.key, error=str(e)))
            continue
        try:
            if session is None:
                session = p.connect(settings, account, interactive=interactive)
            receipt = p.upload(session, item, reporter, now=now)
        except UploadError as e:
            reporter.info(f"  ✗ {item.name}: {e}")
            record_upload(settings, account, item.name, error=str(e))
            done(Result(item.name, account.key, error=str(e)))
            if e.limit_reached:
                reporter.info(f"  Daily limit reached for {account.key} - stopping; try again later.")
                break
            continue
        except ConfigError as e:
            reporter.info(f"✗ {account.key}: {e}")
            record_upload(settings, account, item.name, error=str(e))
            done(Result(item.name, account.key, error=str(e)))
            break
        record_upload(settings, account, item.name, receipt=receipt)
        if item.status == "pending":
            library.mark_uploaded(settings, item)
        done(Result(item.name, account.key, url=receipt.get("url")))
    return results


def upload(settings: Settings, account: Account, names: list[str] | None = None, **kw) -> list[Result]:
    """Upload named items, or every pending item when names is empty."""
    return upload_items(settings, account, resolve_items(settings, account, names), **kw)


def upload_paths(settings: Settings, account: Account, paths: list[Path], **kw) -> list[Result]:
    """Upload arbitrary folders (legacy youtube_upload.py usage). Queue items still move when done."""
    items = [library.item_for_path(settings, p) or MediaItem(account, "external", Path(p)) for p in paths]
    return upload_items(settings, account, items, **kw)
