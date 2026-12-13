# Social Uploader

Publish to **YouTube** (videos, Shorts) and **Instagram** (Reels, photo posts, carousels, stories),
for any number of accounts on each platform, from one place: a double-click menu, a command line,
or any Claude chat (MCP server).

- **Per-account queues.** Every account has its own `pending/` and `uploaded/` folder. An item moves
  to `uploaded/` by itself once it's live, with a receipt holding its link.
- **Configuration, not code.** Paths and credentials go in `.env`; accounts go in `config/accounts.toml`.
  Adding a channel or an Instagram account means adding a few lines there.
- **Safe by default.** Dry-run `check` before anything goes live, a confirmation before every upload,
  and a daily-limit stop per account. Secrets and media are never committed.

## Folder layout

```
youtube-uploader/
├── .env                      your paths and tokens (git-ignored; template: .env.example)
├── config/
│   ├── accounts.toml         your accounts (git-ignored; template: accounts.example.toml)
│   └── accounts.example.toml
├── secrets/                  OAuth files and tokens (git-ignored)
│   ├── youtube/  client_secret.json, <account>.token.json
│   └── google/   drive.token.json (photo hosting)
├── media/                    the queues (git-ignored)
│   ├── youtube/
│   │   └── coach/  pending/  uploaded/
│   └── instagram/
│       ├── rhea/   pending/  uploaded/
│       └── coach/  pending/  uploaded/
├── logs/                     uploader.log (git-ignored)
├── src/social_uploader/      the application
│   ├── config.py             .env + accounts.toml → Settings
│   ├── library.py            queues: list, find, stage, mark uploaded
│   ├── service.py            upload use cases shared by CLI, menu and MCP
│   ├── platforms/            youtube.py, instagram.py
│   ├── storage.py            temporary photo hosting on Google Drive (Instagram photos)
│   ├── media.py              ffmpeg: photo → JPEG / vertical video
│   ├── cli.py, menu.py       command line and interactive menu
│   └── mcp_server.py         tools for Claude
├── tests/                    unit tests (no network; Instagram runs against a fake API)
├── docs/                     configuration, YouTube, Instagram and Claude guides
├── scripts/                  setup_mcp.bat / .ps1: register the MCP server with Claude
├── uploader.bat              double-click: menu (Windows)  ·  uploader.command (macOS)
├── mcp_server.py             entry point Claude starts (kept at this path)
└── youtube_upload.py         older YouTube-only command, kept for existing scripts and skills
```

## Quick start

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
copy config\accounts.example.toml config\accounts.toml
```

1. Edit `config/accounts.toml`: one block per YouTube channel and Instagram account.
2. Edit `.env`: Instagram tokens. Put the Google OAuth file at `secrets/youtube/client_secret.json`.
3. `uploader.bat init` creates the queue folders; `uploader.bat login youtube:coach` logs in a channel.
4. `uploader.bat doctor --online` checks everything.

Platform setup: [docs/youtube.md](docs/youtube.md), [docs/instagram.md](docs/instagram.md).
All settings: [docs/configuration.md](docs/configuration.md). Claude: [docs/claude-mcp.md](docs/claude-mcp.md).

## Everyday use

Double-click **`uploader.bat`** for the menu: pick an account, then the items, then confirm.
Or use commands. A *target* is `platform:account` (or just the platform, for its default account):

```powershell
uploader.bat accounts                              # accounts, login status, pending/uploaded counts
uploader.bat list instagram:rhea                   # what's waiting for that account
uploader.bat list youtube --status uploaded        # what's live, with links
uploader.bat stage D:\clips\ep5.mp4 --to youtube:coach --to instagram:rhea   # queue a video for two accounts
uploader.bat stage a.jpg b.jpg c.mp4 --to instagram:rhea --name trip          # Instagram carousel
uploader.bat stage poster.jpg --to instagram:rhea --as story                 # Instagram story
uploader.bat check youtube:coach ep5               # dry run: title/caption, schedule, cover - uploads nothing
uploader.bat upload youtube:coach ep5              # upload one (asks first)
uploader.bat upload instagram:rhea --all           # everything pending that's due
uploader.bat schedule on                           # post Instagram items at their instagram.publish_at
uploader.bat schedule status                       # what's scheduled on Instagram
```

An item is a folder: the video plus `metadata.json`, `description.txt`, `thumbnail.jpg` and/or
`instagram_caption.txt` (see [docs/configuration.md](docs/configuration.md#item-folders)). Item names
can be shortened to any unique start, e.g. `seduction-03`.

`stage` hard-links the video into each queue, so one video for three accounts takes the disk space
of one. On Instagram a photo becomes a photo post (or a story or Reel with `--as`). Photos are shared
from your Google Drive for the few seconds Instagram needs to fetch them, then deleted
([docs/instagram.md](docs/instagram.md#photo-hosting-google-drive)).

Or ask Claude in any chat: *"What's pending for instagram:rhea?"*, *"Check part-11 on youtube:coach"*,
*"Upload part-11 to youtube:coach."*

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -t tests
```

## Security

`.env`, `config/accounts.toml`, `secrets/`, `media/` and `logs/` are git-ignored. Tokens are read
from `.env` (or the environment) and are never printed or logged. Instagram tokens can post to
your accounts: never paste one into a chat or a commit.
