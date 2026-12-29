# Social Uploader

Publish to YouTube and Instagram, for any number of accounts, from one queue. Use it from a menu, a command line, or a chat with Claude through its MCP server.

It handles YouTube videos and Shorts, and Instagram Reels, photo posts, carousels and stories. It uses the official YouTube and Instagram APIs, not browser automation.

## How it works

```mermaid
flowchart LR
    M[Menu] --> S[Shared upload service]
    C[Command line] --> S
    A[Claude chat] -->|MCP server, 10 tools| S
    T[Scheduler] --> S
    Q[(Pending queue per account)] --> S
    S --> Y[YouTube API]
    S --> I[Instagram API]
    S --> U[(Uploaded, with a receipt)]
```

Every account has a `pending/` and an `uploaded/` folder. An item moves to `uploaded/` once it is live, with a receipt that holds its link.

## Design decisions

**One upload path for everything.** The menu, command line, chat and scheduler all call the same service, so checks, logs and receipts work the same way everywhere.

**No double posts.** An item is claimed before its upload starts, so the scheduler and a chat cannot post it at the same time. The receipt is saved as soon as a video is up, so a dropped connection later does not cause a second upload.

**Chat uploads run in a fresh process.** An MCP server can stay open for days. Starting a new process for each upload means it never runs outdated code.

**Tests need no network.** The Instagram tests run against a fake API.

## Quick start

Needs Python 3.11 or newer. These steps are for Windows.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
copy config\accounts.example.toml config\accounts.toml
```

1. Add one block per account to `config/accounts.toml`.
2. Put Instagram tokens in `.env`, and the Google OAuth file at `secrets/youtube/client_secret.json`.
3. Run `uploader.bat init`, then `uploader.bat login youtube:cooking`.
4. Run `uploader.bat doctor --online` to check everything.

Guides: [YouTube](docs/youtube.md), [Instagram](docs/instagram.md), [configuration](docs/configuration.md), [Claude](docs/claude-mcp.md).

## Everyday use

Double-click `uploader.bat` for the menu, or use commands. A target is `platform:account`.

```powershell
uploader.bat accounts                              # accounts, login status, counts
uploader.bat list instagram:travel                 # what is waiting
uploader.bat stage D:\clips\ep5.mp4 --to youtube:cooking --to instagram:travel
uploader.bat stage a.jpg b.jpg c.mp4 --to instagram:travel --name trip   # carousel
uploader.bat check youtube:cooking ep5             # dry run, uploads nothing
uploader.bat upload youtube:cooking ep5            # asks first
uploader.bat schedule on                           # post Instagram items at their set time
```

An item is a folder with the media plus `metadata.json`, `description.txt`, `thumbnail.jpg` or `instagram_caption.txt`. See [item folders](docs/configuration.md#item-folders).

Or ask Claude: *"What is pending for instagram:travel?"* or *"Check part-11 on youtube:cooking."*

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -t tests
```

## Security and limits

- `.env`, `config/accounts.toml`, `secrets/`, `media/` and `logs/` are ignored by Git. Tokens are never printed or logged.
- The command line asks before each upload. In a chat, the tool tells Claude to confirm with you first, which is an instruction and not a lock.
- Instagram fetches photos from a link, so they are shared from your Google Drive for a few seconds, then deleted.
- The platforms set daily limits. The tool stops an account when it reaches one.

## Built with

Python, YouTube Data API, Instagram API, Model Context Protocol, ffmpeg. Developed with Claude Code.
