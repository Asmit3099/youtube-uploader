"""Platform registry. Each module provides: NAME, RECEIPT, connect, status, is_due, describe, upload."""

from types import ModuleType

from . import instagram, youtube

PLATFORMS: dict[str, ModuleType] = {youtube.NAME: youtube, instagram.NAME: instagram}


def get(name: str) -> ModuleType:
    return PLATFORMS[name]
