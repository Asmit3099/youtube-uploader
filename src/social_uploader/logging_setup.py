"""File logging: logs/uploader.log (rotated). Console output is handled by the reporters."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from .config import Settings

_configured = False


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
