"""Runs one upload job in its own process, for the MCP server.

A Claude chat's MCP server can run for days. Uploading in a fresh process means every upload uses the
code on disk now, not the code the server loaded when it started (which, for example, predates the
upload_log.txt history). Progress goes to stdout as JSON lines: {"kind": "log"|"progress"|"result", ...}.

    python -m social_uploader.jobrunner '{"target": "instagram:cooking", "items": ["part-04"], "force": false, "now": false}'
"""

from __future__ import annotations

import json
import sys

from . import service
from .config import ConfigError, load_settings
from .logging_setup import configure
from .platforms.base import Reporter


def _emit(kind: str, **data) -> None:
    print(json.dumps({"kind": kind, **data}, ensure_ascii=False), flush=True)


class _PipeReporter(Reporter):
    def info(self, message: str) -> None:
        super().info(message)
        _emit("log", text=message)

    def progress(self, label: str, percent: int) -> None:
        _emit("progress", label=label, percent=percent)


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    spec = json.loads((argv if argv is not None else sys.argv[1:])[0])
    try:
        settings = load_settings()
        configure(settings)
        account = settings.resolve(spec["target"])
        items = service.resolve_items(settings, account, spec.get("items") or None)
        service.upload_items(settings, account, items, force=spec.get("force", False), now=spec.get("now", False),
                             reporter=_PipeReporter(), on_result=lambda r: _emit("result", result=r))
    except ConfigError as e:
        _emit("log", text=f"ERROR: {e}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
