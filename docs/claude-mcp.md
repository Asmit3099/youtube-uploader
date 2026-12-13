# Use the uploader from any Claude chat (MCP server)

`mcp_server.py` gives Claude tools for your queues. The Claude desktop app runs it on this computer,
so every chat linked to it (desktop app, or claude.ai/phone while the app is open) can use them.

## Register it

Quit Claude fully (system tray → Quit), double-click **`scripts\setup_mcp.bat`**, reopen Claude.
The script installs the requirements into `.venv`, checks the server loads, and adds
`youtube-uploader` to every Claude desktop config it finds (including the newer
`%LOCALAPPDATA%\Claude-Data\...` location). Safe to run again.

Claude Code (terminal or IDE):
```powershell
claude mcp add youtube-uploader -- D:\Desktop\Projects\youtube-uploader\.venv\Scripts\python.exe D:\Desktop\Projects\youtube-uploader\mcp_server.py
```

Already registered before? Nothing to change: the path is the same. Restart Claude (and close
other Claude Code sessions) so it loads the new tools.

## Tools

| Tool | What it does |
|---|---|
| `list_accounts` | accounts per platform, login status, pending/uploaded counts (`online` checks logins live) |
| `list_media` | items in a target's queue (`pending`, `uploaded` or `all`), with links |
| `check_media` | dry run of one or all pending items; uploads nothing |
| `upload_media` | uploads named items or all pending to one account, in the background |
| `job_status` | progress and links of an upload job |
| `stage_media` | puts a folder, video, photo or several files (a carousel) into one or more accounts' queues; `instagram_type` = reel, post, carousel or story |
| `prepare_media` | creates a pending item from a video file plus title, description, caption, schedule… (`instagram_type` reel or story) |

Targets are `platform:account`, e.g. `youtube:coach`, `instagram:rhea`.

## Examples

- *"What's pending on each account?"*
- *"Stage D:\clips\ep5.mp4 for instagram:rhea and youtube:coach."*
- *"Make a carousel for instagram:rhea from D:\pics\1.jpg, 2.jpg and 3.mp4."*
- *"Post D:\pics\poster.jpg as a story on instagram:coach."*
- *"Check part-11 on youtube:coach, then upload it."*
- *"Post everything that's due on instagram:rhea."*

Claude is asked to confirm with you before `upload_media`: uploads are public or scheduled as the
item's metadata says.
