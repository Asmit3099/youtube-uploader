#!/usr/bin/env python3
"""Backward-compatible YouTube entry point (used by the youtube-upload skill and older scripts).

    python youtube_upload.py "<video folder>" [--dry-run] [--force]
    python youtube_upload.py "<parent folder>" --all [--dry-run] [--force]

The account is taken from the folder's place in the media library
(media/youtube/<account>/...), otherwise the default YouTube account.
Prefer the full CLI for new work:  uploader upload youtube:<account> <item> | --all
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from social_uploader import library, service  # noqa: E402
from social_uploader.config import ConfigError, load_settings  # noqa: E402
from social_uploader.logging_setup import configure  # noqa: E402
from social_uploader.platforms import youtube  # noqa: E402
from social_uploader.platforms.base import ConsoleReporter  # noqa: E402


def _account_for(settings, folder: Path):
    item = library.item_for_path(settings, folder)
    if item and item.account.platform == "youtube":
        return item.account
    try:  # a queue folder itself: media/youtube/<account>/<status>
        rel = folder.resolve().relative_to(settings.media_root.resolve()).parts
        if len(rel) >= 2 and rel[0] == "youtube":
            return settings.account("youtube", rel[1])
    except (ValueError, ConfigError):
        pass
    return settings.account("youtube")


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    ap =argparse.ArgumentParser(description="Upload video folder(s) to YouTube")
    ap.add_argument("folder", nargs="?", help="Video folder (or parent folder with --all)")
    ap.add_argument("--all", action="store_true", help="Upload every not-yet-uploaded subfolder")
    ap.add_argument("--dry-run", action="store_true", help="Validate only, don't upload")
    ap.add_argument("--force", action="store_true", help="Re-upload even if uploaded.json exists")
    args = ap.parse_args(argv)
    try:
        settings = load_settings()
        configure(settings)
        if not args.folder:
            print("Give a video folder, e.g.:  python youtube_upload.py media/youtube/cooking/pending/part-11\n"
                  "Or use the menu:  uploader.bat")
            return 2
        root = Path(args.folder).expanduser()
        if not root.is_absolute():
            root = (Path.cwd() / root) if (Path.cwd() / root).exists() else settings.root / root
        if not root.exists() and Path(args.folder).parts[:1] == ("videos",):
            account = settings.account("youtube")
            root = settings.queue_dir(account, "pending") / Path(*Path(args.folder).parts[1:])
            print(f"(videos/ moved: using {root})")
        if not root.is_dir():
            print(f"Not a folder: {root}")
            return 2
        account = _account_for(settings, root)
        folders = sorted(p for p in root.iterdir() if p.is_dir()) if args.all else [root]

        todo = []
        for f in folders:
            if (f / youtube.RECEIPT).exists() and not args.force:
                print(f"- skip (already uploaded): {f.name}")
                continue
            try:
                youtube.load_job(f)
                todo.append(f)
            except Exception as e:  # noqa: BLE001
                print(f"✗ {f.name}: {e}")
        if not todo:
            print("Nothing to upload.")
            return 1
        if args.dry_run:
            for f in todo:
                print(f"\n✓ {f.name}  ({account.key})")
                print(youtube.describe(library.MediaItem(account, "external", f)))
            return 0
        results = service.upload_paths(settings, account, todo, force=args.force, interactive=True,
                                       reporter=ConsoleReporter())
        ok = sum(1 for r in results if r.url and not r.skipped)
        print(f"\nDone: {ok}/{len(todo)} uploaded.")
        return 0 if ok == len(todo) else 1
    except ConfigError as e:
        print(f"✗ {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
