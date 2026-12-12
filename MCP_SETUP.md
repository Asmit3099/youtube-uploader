# Use the uploader from ANY Claude chat (desktop app MCP server)

This registers `mcp_server.py` with the Claude desktop app. The app runs it natively on Windows,
so every chat linked to this computer (desktop app, or claude.ai/phone while the desktop app is open)
gets YouTube upload tools.

## 1. Install the MCP library into your venv (once)
```
cd D:\Desktop\Projects\youtube-uploader
.venv\Scripts\python.exe -m pip install "mcp>=1.2"
```

## 2. Register the server
Claude desktop app → **Settings → Developer → Edit Config**. This opens
`%APPDATA%\Claude\claude_desktop_config.json`. Add the `youtube-uploader` entry
(merge it into `mcpServers` if the file already has other servers):

```json
{
  "mcpServers": {
    "youtube-uploader": {
      "command": "D:\\Desktop\\Projects\\youtube-uploader\\.venv\\Scripts\\python.exe",
      "args": ["D:\\Desktop\\Projects\\youtube-uploader\\mcp_server.py"]
    }
  }
}
```

Newer app versions read `%LOCALAPPDATA%\Claude-Data\<install id>\claude_desktop_config.json`
instead. Easiest: quit Claude, double-click `setup_mcp.bat` (it updates every location), reopen.

## 3. Restart the desktop app fully
Quit it from the system tray (not just close the window), then reopen.
Settings → Developer (older versions) or Settings → Plugins → Connectors (newer versions)
should list **youtube-uploader**.

## 4. Use it
In any chat: *"Upload the video in my youtube-uploader videos folder called episode-5, public."*
or, after making a video in a chat: *"Upload this to YouTube, title …, schedule Friday 6 pm."*

## Instagram
The same server can post Reels to Instagram (`instagram_account`, `instagram_check`,
`instagram_post`). Connect your account once first: see INSTAGRAM_SETUP.md.

Notes
- Login: `token.json` from your earlier runs is reused, so no browser login is needed.
- Videos Claude makes in a chat are saved to `D:\Desktop\Projects\youtube-uploader\videos\inbox`.
  The first time in each chat, approve the folder-access prompt for `...\youtube-uploader\videos`.
- Claude Code in VS Code can use the same server:
  `claude mcp add youtube-uploader -- D:\Desktop\Projects\youtube-uploader\.venv\Scripts\python.exe D:\Desktop\Projects\youtube-uploader\mcp_server.py`
