# YouTube setup (one time, ~15 minutes)

## 1. Get your Google API key file (`client_secret.json`)
1. Go to https://console.cloud.google.com/ → create a new project (e.g. "My YouTube Uploader").
2. **APIs & Services → Library** → search **YouTube Data API v3** → **Enable**.
3. **APIs & Services → OAuth consent screen** (Google Auth Platform):
   - User type: **External**, fill app name + your email.
   - **Audience → Test users** → add the Google account that owns your YouTube channel.
   - Click **Publish app** (moves it to "In production"). This stops your login from expiring every 7 days.
     You'll see an "unverified app" warning when you log in — that's fine, it's your own app: click *Advanced → Go to app*.
4. **Credentials → Create credentials → OAuth client ID** → type **Desktop app** → **Download JSON**.
5. Rename the file to `client_secret.json` and put it in `secrets/youtube/`
   (or set `YOUTUBE_CLIENT_SECRET_FILE` in `.env`). See `client_secret.example.json` for the format.

## 2. Install
See the README quick start (Python 3.11+, `pip install -r requirements.txt`, copy `.env.example`
and `config/accounts.example.toml`).

## 3. Verify your channel (for custom thumbnails)
Go to https://www.youtube.com/verify and verify with your phone. Without this, the video uploads but the thumbnail is rejected.

The thumbnail is set once YouTube has finished processing the video (a minute or two for a Short):
YouTube only applies a Short's custom thumbnail after that, so the upload waits for it. To set it again
on a video already uploaded:  `uploader thumbnail youtube:cooking <item>`

## 4. Log in each channel
Add the channel to `config/accounts.toml`:
```toml
[youtube.cooking]
channel = "My channel"
```
then run `uploader.bat login youtube:cooking`. Your browser opens; log in with the Google account that
owns the channel. The token is saved to `secrets/youtube/cooking.token.json` and renewed automatically.
More channels: another `[youtube.<name>]` block and another `login`; the same `client_secret.json` works.

## 5. Queue and upload
```
media/youtube/cooking/pending/
  my-first-video/
    video.mp4
    thumbnail.jpg
    metadata.json      ← copy metadata.example.json and edit
    description.txt    ← optional (easier for long descriptions)
```
Create such a folder by hand, or `uploader.bat stage <folder or video> --to youtube:cooking`.

```powershell
uploader.bat check youtube:cooking my-first-video     # dry run
uploader.bat upload youtube:cooking my-first-video    # upload (asks first)
uploader.bat upload youtube:cooking --all             # every pending item
```
Or double-click `uploader.bat` for the menu. Uploaded items move to `media/youtube/cooking/uploaded/`
with `uploaded.json` (video id and link).

The older `python youtube_upload.py <folder> [--all] [--dry-run] [--force]` still works; it picks
the account from the folder's location in `media/youtube/<account>/`, else the default.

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
- Default: ~100 uploads/day per project. YouTube's own per-channel daily limit also applies
  (`uploadLimitExceeded`): the run stops for that channel and the rest stay pending.
- `secrets/` is git-ignored; keep `client_secret.json` and the token files private.
