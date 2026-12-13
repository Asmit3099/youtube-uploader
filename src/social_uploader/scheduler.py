"""Scheduled Instagram posts.

The Instagram API can't schedule, so something on this PC has to publish at the right time:
`uploader due` posts every Instagram item whose instagram.publish_at has come (uploading it up to
10 minutes early so it goes live on the minute). `uploader schedule on` makes Windows run that
every 5 minutes in the background. Only items with an instagram.publish_at are ever posted this way.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import library, service
from .config import Settings
from .platforms import instagram
from .platforms.base import Reporter

TASK_NAME = "Social Uploader - scheduled posts"
EVERY_MINUTES = 5
STALE_LOCK = 3 * 60 * 60  # a run never takes this long; an older lock was left by a crash


class Busy(RuntimeError):
    pass


@contextmanager
def lock(settings: Settings):
    """One `due` run at a time, so a slow upload is never started twice."""
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    path = settings.log_dir / "scheduler.lock"
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.time() - path.stat().st_mtime < STALE_LOCK:
                raise Busy("another scheduled run is still posting") from None
            path.unlink(missing_ok=True)
    else:
        raise Busy("could not take the scheduler lock")
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield
    finally:
        path.unlink(missing_ok=True)


def due_items(settings: Settings) -> list[tuple[object, list]]:
    """(account, items) for every Instagram account with scheduled items whose time has come."""
    out = []
    for account in settings.accounts.get("instagram", {}).values():
        items = []
        for item in library.items(settings, account, "pending"):
            try:
                if instagram.is_scheduled(item) and instagram.is_due(item):
                    items.append(item)
            except (ValueError, OSError):
                items.append(item)  # broken metadata: let upload_items report it
        if items:
            out.append((account, items))
    return out


def upcoming(settings: Settings) -> list[tuple[str, object]]:
    """(account key / item, publish time) of every scheduled Instagram item, soonest first."""
    rows = []
    for account in settings.accounts.get("instagram", {}).values():
        for item in library.items(settings, account, "pending"):
            try:
                job = instagram.load_job(item.path)
            except (ValueError, OSError):
                continue
            if job["scheduled"]:
                rows.append((f"{account.key} / {item.name}", job["publish_at"]))
    return sorted(rows, key=lambda r: r[1])


def run_due(settings: Settings, reporter: Reporter, dry_run: bool = False) -> list:
    results = []
    with lock(settings):
        for account, items in due_items(settings):
            if dry_run:
                for i in items:
                    reporter.info(f"would post: {account.key} / {i.name}")
                continue
            results += service.upload_items(settings, account, items, reporter=reporter)
    return results


# ---------------------------------------------------------------- Windows Task Scheduler
def _launcher(settings: Settings) -> Path:
    return settings.root / "scripts" / "run_due.pyw"


def _pythonw() -> Path:
    exe = Path(sys.executable)
    w = exe.with_name("pythonw.exe")
    return w if w.exists() else exe


def _schtasks(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["schtasks", *args], capture_output=True, text=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def task_status() -> str | None:
    """Next run time if the Windows task exists, else None."""
    if os.name != "nt":
        return None
    r = _schtasks("/Query", "/TN", TASK_NAME, "/FO", "LIST")
    if r.returncode != 0:
        return None
    for line in r.stdout.splitlines():
        if line.lower().startswith("next run time"):
            return line.split(":", 1)[1].strip()
    return "on"


def enable(settings: Settings) -> str:
    if os.name != "nt":
        raise RuntimeError("Background scheduling is set up for Windows only. Elsewhere, run "
                           "`uploader due` every 5 minutes with cron.")
    cmd = f'"{_pythonw()}" "{_launcher(settings)}"'
    r = _schtasks("/Create", "/TN", TASK_NAME, "/TR", cmd, "/SC", "MINUTE", "/MO", str(EVERY_MINUTES), "/F")
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip())
    return task_status() or "on"


def disable() -> bool:
    if os.name != "nt" or task_status() is None:
        return False
    r = _schtasks("/Delete", "/TN", TASK_NAME, "/F")
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip())
    return True
