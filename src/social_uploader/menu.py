"""Interactive menu (run `uploader` with no arguments, or double-click uploader.bat)."""

from __future__ import annotations

from pathlib import Path

from . import library, service
from .config import ConfigError, Settings
from .platforms.base import ConsoleReporter


def _pick(prompt: str, options: list[str], allow_all: bool = False) -> list[int] | None:
    for n, o in enumerate(options, 1):
        print(f"  {n}. {o}")
    extra = ", a = all" if allow_all else ""
    raw = input(f"{prompt} (number{'s, e.g. 1 3 5' if allow_all else ''}{extra}, Enter = back): ").strip().lower()
    if not raw:
        return None
    if allow_all and raw in ("a", "all"):
        return list(range(len(options)))
    try:
        picks = [int(x) - 1 for x in raw.replace(",", " ").split()]
    except ValueError:
        print("Please type numbers.")
        return None
    if not picks or any(p < 0 or p >= len(options) for p in picks) or (len(picks) > 1 and not allow_all):
        print("Not a valid choice.")
        return None
    return picks


def _pick_account(settings: Settings):
    accounts = settings.all_accounts()
    rows = {r["account"]: r for r in service.overview(settings)}
    pick = _pick("Account", [f"{a.key:<20} {a.handle:<28} pending {rows[a.key]['pending']}, "
                             f"uploaded {rows[a.key]['uploaded']}" for a in accounts])
    return accounts[pick[0]] if pick else None


def run_menu(settings: Settings) -> int:
    library.ensure_queues(settings)
    actions = ["Show accounts and queues", "Check pending items (dry run)", "Upload pending items",
               "Stage a file or folder into a queue", "Show uploaded items"]
    while True:
        print("\n=== Social Uploader ===")
        choice = _pick("Choose", actions)
        if not choice:
            return 0
        try:
            {0: _show, 1: _check, 2: _upload, 3: _stage, 4: _uploaded}[choice[0]](settings)
        except ConfigError as e:
            print(f"✗ {e}")


def _show(settings):
    for r in service.overview(settings):
        print(f"  {r['account']:<20} {r['handle']:<28} pending {r['pending']:>3}  uploaded {r['uploaded']:>3}  - {r['status']}")


def _choose_items(settings, account, status="pending"):
    its = library.items(settings, account, status)
    if not its:
        print(f"Nothing {status} in {account.key}.")
        return []
    picks = _pick("Items", [i.name for i in its], allow_all=True)
    return [its[p] for p in picks] if picks else []


def _check(settings):
    account = _pick_account(settings)
    for i in (_choose_items(settings, account) if account else []):
        try:
            print("\n" + service.check(settings, i))
        except (ValueError, OSError) as e:
            print(f"\n✗ {i.name}: {e}")


def _upload(settings):
    account = _pick_account(settings)
    its = _choose_items(settings, account) if account else []
    if not its:
        return
    if input(f"Upload {len(its)} item(s) to {account.key} ({account.handle})? Type yes: ").strip().lower() != "yes":
        print("Cancelled.")
        return
    service.upload_items(settings, account, its, interactive=True, reporter=ConsoleReporter())


def _stage(settings):
    print("Drag a folder, video or photo here and press Enter. Several files (one per line) make a carousel.")
    srcs = []
    while True:
        line = input(f"  file {len(srcs) + 1} (Enter when done): " if srcs else "  path: ").strip().strip('"')
        if not line:
            break
        srcs.append(Path(line))
    if not srcs:
        return
    accounts = settings.all_accounts()
    picks = _pick("Stage for which account(s)", [f"{a.key}  {a.handle}" for a in accounts], allow_all=True)
    if not picks:
        return
    chosen = [accounts[p] for p in picks]
    as_type = None
    if len(srcs) == 1 and any(a.platform == "instagram" for a in chosen):
        types = ["automatic (video = reel, photo = post)", "reel", "post", "story"]
        t = _pick("Instagram type", types)
        as_type = None if not t or t[0] == 0 else types[t[0]]
    for s in library.stage(settings, srcs, chosen, as_type=as_type):
        print(f"✓ staged for {s.account.key}: {s.path}")


def _uploaded(settings):
    account = _pick_account(settings)
    for i in (library.items(settings, account, "uploaded") if account else []):
        print(f"  ✓ {i.name}  →  {i.url or '(no link)'}")
