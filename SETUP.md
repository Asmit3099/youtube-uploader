# One-Click YouTube Uploader — Setup (one time, ~15 minutes)

## 1. Get your Google API key file (`client_secret.json`)
1. Go to https://console.cloud.google.com/ → create a new project (e.g. "My YouTube Uploader").
2. **APIs & Services → Library** → search **YouTube Data API v3** → **Enable**.
3. **APIs & Services → OAuth consent screen** (Google Auth Platform):
   - User type: **External**, fill app name + your email.
   - **Audience → Test users** → add the Google account that owns your YouTube channel.
   - Click **Publish app** (moves it to "In production"). This stops your login from expiring every 7 days.
     You'll see an "unverified app" warning when you log in — that's fine, it's your own app: click *Advanced → Go to app*.
4. **Credentials → Create credentials → OAuth client ID** → type **Desktop app** → **Download JSON**.
5. Rename the file to `client_secret.json` and put it in this folder (next to `youtube_upload.py`).
   (See `client_secret.example.json` for the expected format.)

## 2. Install Python + libraries
- Install Python 3.9+ from https://python.org (Windows: tick "Add Python to PATH").
- In this folder, run:
  ```
  pip install -r requirements.txt
  ```

## 3. Verify your channel (for custom thumbnails)
Go to https://www.youtube.com/verify and verify with your phone. Without this, the video uploads but the thumbnail is rejected.

## 4. Prepare a video folder
```
videos/
  my-first-video/
    video.mp4
    thumbnail.jpg
    metadata.json      ← copy metadata.example.json and edit
    description.txt    ← optional (easier for long descriptions)
```

## 5. Upload — one click
- **Windows:** double-click `upload.bat` → pick the video folder. (Or drag the folder onto `upload.bat`.)
- **Mac:** `chmod +x upload.command` once, then double-click it.
- **Command line:**
  ```
  python youtube_upload.py videos/my-first-video
  python youtube_upload.py videos --all        # every folder not uploaded yet
  python youtube_upload.py videos/my-first-video --dry-run   # check only
  ```
The first run opens your browser to log in to YouTube. After that it's fully automatic (`token.json` is saved).

## metadata.json fields
| field | example | notes |
|---|---|---|
| title | "My video" | max 100 chars, no `<` `>` |
| description | "..." | max 5000 bytes; or use description.txt |
| tags | ["a","b"] | total ≤ 500 chars |
| category | "education" / "gaming" / "27" | name or numeric ID |
| privacy | public / unlisted / private | |
| publish_at | "2026-12-20T18:30:00+05:30" | schedules the video (forces private until then) |
| playlist | "My Tutorials" | created automatically if missing |
| made_for_kids | false | required by YouTube (COPPA) |
| notify_subscribers | true | |
| language | "en" / "hi" | |
| contains_synthetic_media | false | set true for realistic AI-generated content |

## ⚠️ Important: the "private lock"
Google rule: videos uploaded via the API from an **unverified/unaudited** Google Cloud project are **locked to Private**, no matter what privacy you set.
Two options:
- **Quick:** the script uploads everything (title, description, thumbnail, playlist); you then open YouTube Studio and flip it to Public (one click).
- **Permanent fix:** submit the free audit form: https://support.google.com/youtube/contact/yt_api_form
  Choose "Video uploading", describe it as "personal tool to upload my own videos to my own channel". After approval, `privacy` / `publish_at` work directly.

## Limits
- Default: ~100 uploads/day per project (plenty for one channel). YouTube's own per-channel daily limit also applies.
- Keep `client_secret.json` and `token.json` private — don't share or upload them.
