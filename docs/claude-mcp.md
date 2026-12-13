# Use the uploader from any Claude chat (MCP server)

`mcp_server.py` gives Claude tools for your queues. It runs on this computer, so it works in chats of
the Claude desktop app and in Claude Code sessions here. A chat on claude.ai in a browser or in the phone
app can't reach it, except a session running on this computer that you remote-control from there (the PC
must be on).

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
| `schedule_post` | sets or changes an item's time (`""` removes it), optionally with a new Instagram caption. Instagram: posted automatically then. YouTube: still uploaded with `upload_media`, published by YouTube then |
| `set_caption` | replaces the Instagram caption, or the YouTube description, of a pending item |
| `scheduled_posts` | what's scheduled on Instagram and YouTube, and whether background posting is on |

Targets are `platform:account`, e.g. `youtube:coach`, `instagram:rhea`.

## Examples

- *"What's pending on each account?"*
- *"Stage D:\clips\ep5.mp4 for instagram:rhea and youtube:coach."*
- *"Make a carousel for instagram:rhea from D:\pics\1.jpg, 2.jpg and 3.mp4."*
- *"Post D:\pics\poster.jpg as a story on instagram:coach."*
- *"Check part-11 on youtube:coach, then upload it."*
- *"Post everything that's due on instagram:rhea."*
- *"Schedule part-04 on instagram:coach for tomorrow 6:30 pm, and change 'Subscribe' to 'Follow' in the caption."*
- *"What's scheduled this week?"*

Claude is asked to confirm with you before `upload_media` and `schedule_post`: uploads are public or
scheduled as the item's metadata says. Scheduled Instagram posts need background posting turned on
once (`uploader.bat schedule on`, see [instagram.md](instagram.md#scheduled-posts)); otherwise
`schedule_post` warns.

After updating the uploader, restart the Claude desktop app so its chats load the new version.
