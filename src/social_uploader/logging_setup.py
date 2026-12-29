"""File logging: logs/uploader.log (rotated), plus the upload_log.txt history of every upload.

Console output is handled by the reporters."""

from __future__ import annotations

import logging
from datetime import datetime
from logging.handlers import RotatingFileHandler

from .config import Account, Settings

_configured = False
_PLATFORM_NAMES = {"youtube": "YouTube", "instagram": "Instagram"}


def configure(settings: Settings, level: int = logging.INFO) -> None:
    global _configured
    if _configured:
        return
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(settings.log_dir / "uploader.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger = logging.getLogger("social_uploader")
    logger.setLevel(level)
    logger.addHandler(handler)
    logger.propagate = False
    _configured = True


def _where(account: Account, receipt: dict | None) -> str:
    """The channel or page, by name: 'Alpha Dating Cooking (youtube:cooking)', '@someone (instagram:cooking)'."""
    if account.platform == "instagram" and receipt and receipt.get("username"):
        name = f"@{receipt['username']}"
    else:
        name = account.handle
    return f"{name} ({account.key})"


def record_upload(settings: Settings, account: Account, item: str, *, receipt: dict | None = None,
                  error: str | None = None) -> None:
    """Append one line per upload attempt to upload_log.txt, for every platform and every entry point.

    A failure to write the log never fails the upload: it only goes to logs/uploader.log.
    """
    fields = [datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
              f"{_PLATFORM_NAMES.get(account.platform, account.platform):<9}",
              _where(account, receipt)]
    if error is not None:
        fields += ["FAILED", item, " ".join(str(error).split())]
    else:
        receipt = receipt or {}
        kind = receipt.get("type")
        fields += ["POSTED" if account.platform == "instagram" else "UPLOADED",
                   f"{item} ({kind})" if kind else item]
        if receipt.get("title"):
            fields.append(f'"{receipt["title"]}"')
        fields.append(receipt.get("url") or "(no link)")
        if receipt.get("scheduled_for"):
            fields.append(f"goes public {receipt['scheduled_for']}")
    try:
        settings.upload_log.parent.mkdir(parents=True, exist_ok=True)
        with settings.upload_log.open("a", encoding="utf-8") as f:
            f.write(" | ".join(fields) + "\n")
    except OSError as e:
        logging.getLogger("social_uploader").warning("Could not write %s: %s", settings.upload_log, e)
