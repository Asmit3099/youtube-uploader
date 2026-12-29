"""Command-line interface.

    uploader                                  interactive menu
    uploader accounts [--online]              accounts, login status, queue sizes
    uploader list [TARGET] [--status S]       items in queues (pending, uploaded or all)
    uploader check TARGET [ITEM ...]          dry run: validate items, upload nothing
    uploader upload TARGET ITEM ... | --all   upload items (asks first unless -y)
    uploader thumbnail youtube[:ACCOUNT] ITEM set an uploaded video's thumbnail again
    uploader stage SOURCE... --to TARGET ...  put a folder, video, photo(s) into account queues
                    [--as reel|post|carousel|story]   (several files = Instagram carousel)
    uploader login TARGET                     YouTube: browser login. Instagram: check the token
    uploader login drive                      Google Drive login (photo hosting for Instagram photos)
    uploader doctor [--online]                check configuration, secrets and folders
    uploader init                             create the queue folders

TARGET is a platform and account: youtube:cooking, instagram:travel (or just youtube for the default).
ITEM is a folder name in the queue, or a unique start of it (part-11, intro-03).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, library, platforms, scheduler, service, storage
from .config import PLATFORMS, ConfigError, Settings, load_settings
from .logging_setup import configure
from .platforms.base import ConsoleReporter


def _confirm(question: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    try:
        if not sys.stdin or not sys.stdin.isatty():
            raise EOFError
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        print(f"{question}\nNo one to ask in a non-interactive run: add -y to confirm.")
        return False


def _accounts_for(settings: Settings, target: str | None):
    if not target:
        return settings.all_accounts()
    if ":" not in target and target.lower() in PLATFORMS:
        return list(settings.accounts.get(target.lower(), {}).values())
    return [settings.resolve(target)]


# --------------------------------------------------------------------------- commands
def cmd_accounts(settings: Settings, args) -> int:
    rows = service.overview(settings, online=args.online)
    if not rows:
        print("No accounts configured. Edit config/accounts.toml.")
        return 1
    w = max(len(r["account"]) for r in rows)
    print(f"{'ACCOUNT':<{w}}  {'PENDING':>7}  {'UPLOADED':>8}  IDENTITY / STATUS")
    for r in rows:
        star = " (default)" if r["default"] else ""
        print(f"{r['account']:<{w}}  {r['pending']:>7}  {r['uploaded']:>8}  {r['handle']}{star} - {r['status']}")
    return 0


def cmd_list(settings: Settings, args) -> int:
    status = None if args.status == "all" else args.status
    for account in _accounts_for(settings, args.target):
        its = library.items(settings, account, status)
        print(f"\n{account.key}  ({account.handle})  {args.status}: {len(its)}")
        for i in its:
            mark = "✓" if i.status == "uploaded" else "•"
            print(f"  {mark} {i.name}" + (f"  →  {i.url}" if i.url else "") + ("" if status else f"   [{i.status}]"))
    return 0


def cmd_check(settings: Settings, args) -> int:
    account = settings.resolve(args.target)
    its = service.resolve_items(settings, account, args.items)
    if not its:
        print(f"Nothing pending in {account.key}.")
        return 0
    bad = 0
    for i in its:
        try:
            print("\n" + service.check(settings, i))
        except (ValueError, OSError) as e:
            print(f"\n✗ {i.name}: {e}")
            bad += 1
    return 1 if bad else 0


def cmd_upload(settings: Settings, args) -> int:
    account = settings.resolve(args.target)
    if not args.items and not args.all:
        print("Name the item(s) to upload, or use --all for everything pending. Try: uploader list " + account.key)
        return 2
    its = service.resolve_items(settings, account, args.items)
    if not its:
        print(f"Nothing pending in {account.key}.")
        return 0
    names = ", ".join(i.name for i in its[:5]) + (f" and {len(its) - 5} more" if len(its) > 5 else "")
    if not _confirm(f"Upload {len(its)} item(s) to {account.key} ({account.handle}): {names}?", args.yes):
        return 1
    results = service.upload_items(settings, account, its, force=args.force, now=args.now,
                                   interactive=True, reporter=ConsoleReporter())
    ok = sum(1 for r in results if r.url and not r.skipped)
    failed = sum(1 for r in results if r.error)
    print(f"\nDone: {ok} uploaded, {failed} failed, {len(results) - ok - failed} skipped.")
    return 1 if failed else 0


def cmd_thumbnail(settings: Settings, args) -> int:
    from .platforms import youtube
    account = settings.resolve(args.target)
    if account.platform != "youtube":
        print("Only YouTube thumbnails can be set after upload. An Instagram Reel's cover can only be changed in the app.")
        return 2
    bad = 0
    for name in args.items:
        try:
            item = library.find(settings, account, name, status=None)
            print(f"\n▶ {item.name}  →  {account.key}")
            bad += not youtube.reapply_thumbnail(settings, item, ConsoleReporter())
        except (ValueError, ConfigError) as e:
            print(f"✗ {name}: {e}")
            bad += 1
    return 1 if bad else 0


def cmd_due(settings: Settings, args) -> int:
    from datetime import datetime
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        if args.quiet and not scheduler.due_items(settings):
            return 0
        print(f"[{stamp}] posting scheduled Instagram items" + (" (dry run)" if args.dry_run else ""))
        results = scheduler.run_due(settings, ConsoleReporter(), dry_run=args.dry_run)
    except scheduler.Busy as e:
        print(f"[{stamp}] skipped: {e}")
        return 0
    if not results and not args.dry_run:
        print("Nothing due.")
    return 1 if any(r.error for r in results) else 0


def cmd_schedule(settings: Settings, args) -> int:
    try:
        if args.action == "on":
            nxt = scheduler.enable(settings)
            print(f"✓ Windows will run `uploader due` every {scheduler.EVERY_MINUTES} minutes in the background "
                  f"(next: {nxt}).\n  Posts go out while you're logged in and the PC is awake. Log: logs/scheduler.log")
        elif args.action == "off":
            print("✓ Background scheduling turned off." if scheduler.disable() else "It was already off.")
    except RuntimeError as e:
        print(f"✗ {e}")
        return 1
    if args.action == "status":
        st = scheduler.task_status()
        print(f"Background scheduling: {'on (next check: ' + st + ')' if st else 'off  (turn on: uploader schedule on)'}")
        rows = scheduler.upcoming(settings)
        print("Scheduled Instagram posts:" if rows else "No Instagram posts scheduled.")
        for name, when in rows:
            print(f"  {when.astimezone():%Y-%m-%d %H:%M}  {name}")
    return 0


def cmd_stage(settings: Settings, args) -> int:
    accounts = [settings.resolve(t) for t in args.to]
    staged = library.stage(settings, [Path(s) for s in args.source], accounts, name=args.name, copy=args.copy,
                           as_type=args.as_type, reel_seconds=args.seconds)
    for s in staged:
        kind = ""
        if s.account.platform == "instagram":
            try:
                kind = f" (as {platforms.instagram.load_job(s.path)['type']})"
            except ValueError:
                pass
        print(f"✓ staged for {s.account.key}{kind}: {s.path}")
    print("Add or edit metadata.json / description.txt / instagram_caption.txt there, then run: uploader check <target>")
    return 0


def cmd_login(settings: Settings, args) -> int:
    if (args.target or "").lower() in ("drive", "google-drive", "gdrive"):
        print("Opening your browser: log in with the Google account whose Drive should host the photos.")
        print("The uploader only gets access to files it creates itself (drive.file).")
        email = storage.login(settings)
        print(f"✓ Google Drive connected: {email}. Token saved to {storage.token_file(settings)}")
        print("Check it end to end with:  uploader.bat doctor --online")
        return 0
    for account in _accounts_for(settings, args.target):
        if account.platform == "youtube":
            yt = platforms.youtube.connect(settings, account, interactive=True)
            print(f"✓ {account.key}: logged in as channel '{platforms.youtube.channel_title(yt)}'. "
                  f"Token saved to {settings.youtube_token_file(account)}")
        else:
            ig = platforms.instagram
            token = ig.token_for(settings, account.options["token_env"])
            mode, accs = ig.discover(settings, token)
            reach = ", ".join(f"@{a['username']}" for a in accs)
            print(f"{account.key}: {account.options['token_env']} ({mode} login) reaches {reach}")
            want = account.options.get("username", "")
            ok = want and want.lower() in {a["username"].lower() for a in accs}
            print(f"  {'✓' if ok else '✗'} configured username: @{want or '(not set)'}")
    return 0


def cmd_doctor(settings: Settings, args) -> int:
    problems = 0

    def line(ok: bool, text: str):
        nonlocal problems
        problems += 0 if ok else 1
        print(f"  {'✓' if ok else '✗'} {text}")

    print(f"Project:  {settings.root}")
    line((settings.root / ".env").exists(), ".env present (copy .env.example)")
    line(settings.accounts_file.exists(), f"accounts file {settings.accounts_file}")
    line(settings.media_root.exists(), f"media root {settings.media_root}")
    if settings.accounts.get("youtube"):
        line(settings.youtube_client_secret.exists(), f"YouTube client secret {settings.youtube_client_secret}")
    if settings.accounts.get("instagram"):
        st = storage.status(settings, args.online)
        print(f"  {'✓' if not st.startswith(('not set up', 'problem')) else '·' if st.startswith('not set up') else '✗'} "
              f"photo hosting (Google Drive): {st}")
        problems += st.startswith("problem")
    for a in settings.all_accounts():
        st = platforms.get(a.platform).status(settings, a, args.online)
        line(not any(w in st for w in ("not ", "missing", "problem")), f"{a.key} ({a.handle}): {st}")
        for s in ("pending", "uploaded"):
            if not settings.queue_dir(a, s).exists():
                line(False, f"{a.key}: queue folder {s}/ missing (run: uploader init)")
    print("All good." if not problems else f"{problems} problem(s) found.")
    return 1 if problems else 0


def cmd_init(settings: Settings, args) -> int:
    library.ensure_queues(settings)
    for a in settings.all_accounts():
        print(f"✓ {settings.queue_dir(a, 'pending').parent}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="uploader", description="Upload videos to YouTube and Instagram from per-account queues.")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.add_argument("--env-file", help="use this .env instead of the project's")
    sub = ap.add_subparsers(dest="command")

    s = sub.add_parser("accounts", help="accounts, login status and queue sizes")
    s.add_argument("--online", action="store_true", help="also check each login with the platform")
    s.set_defaults(func=cmd_accounts)

    s = sub.add_parser("list", help="list queue items")
    s.add_argument("target", nargs="?", help="youtube, instagram, youtube:cooking, instagram:travel ... (default: all)")
    s.add_argument("--status", choices=["pending", "uploaded", "all"], default="pending")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("check", help="dry run: validate items without uploading")
    s.add_argument("target")
    s.add_argument("items", nargs="*", help="item names (default: all pending)")
    s.set_defaults(func=cmd_check)

    s = sub.add_parser("upload", help="upload items")
    s.add_argument("target")
    s.add_argument("items", nargs="*")
    s.add_argument("--all", action="store_true", help="upload everything pending")
    s.add_argument("--force", action="store_true", help="upload again even if already uploaded")
    s.add_argument("--now", action="store_true", help="Instagram: ignore publish_at and post now")
    s.add_argument("-y", "--yes", action="store_true", help="don't ask for confirmation")
    s.set_defaults(func=cmd_upload)

    s = sub.add_parser("thumbnail", help="YouTube: set an uploaded video's thumbnail again (waits for processing)")
    s.add_argument("target")
    s.add_argument("items", nargs="+")
    s.set_defaults(func=cmd_thumbnail)

    s = sub.add_parser("stage", help="put a folder, video or photo(s) into account queues")
    s.add_argument("source", nargs="+", help="a folder, a video, a photo, or several files for a carousel")
    s.add_argument("--as", dest="as_type", choices=library.INSTAGRAM_TYPES,
                   help="Instagram type (default: video=reel, photo=post, several files=carousel)")
    s.add_argument("--to", action="append", required=True, metavar="TARGET", help="repeat for several accounts")
    s.add_argument("--name", help="item folder name (default: source name)")
    s.add_argument("--copy", action="store_true", help="copy the video instead of hard-linking it")
    s.add_argument("--seconds", type=int, default=6, help="photo -> video length (YouTube, or --as reel)")
    s.set_defaults(func=cmd_stage)

    s = sub.add_parser("due", help="post the scheduled Instagram items whose time has come")
    s.add_argument("--dry-run", action="store_true", help="only list what would be posted")
    s.add_argument("--quiet", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_due)

    s = sub.add_parser("schedule", help="background posting of scheduled Instagram items: on, off, status")
    s.add_argument("action", nargs="?", choices=["on", "off", "status"], default="status")
    s.set_defaults(func=cmd_schedule)

    s = sub.add_parser("login", help="YouTube: browser login; Instagram: check the token; drive: Google Drive login")
    s.add_argument("target", nargs="?")
    s.set_defaults(func=cmd_login)

    s = sub.add_parser("doctor", help="check configuration, secrets and folders")
    s.add_argument("--online", action="store_true")
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser("init", help="create the queue folders for every account")
    s.set_defaults(func=cmd_init)
    return ap


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(env_file=Path(args.env_file) if args.env_file else None)
        configure(settings)
        if not args.command:
            from .menu import run_menu
            return run_menu(settings)
        return args.func(settings, args)
    except ConfigError as e:
        print(f"✗ {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
