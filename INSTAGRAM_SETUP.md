# Post your videos to Instagram as Reels

`instagram_upload.py` posts the same video folders you use for YouTube as Instagram Reels,
through Instagram's official API. Claude can use it too: the youtube-uploader MCP server has
`instagram_account`, `instagram_check` and `instagram_post` tools.

## One-time setup (about 10 minutes)

### 1. Make your Instagram account a professional account
Personal accounts can't post through the API. In the Instagram app:
**Settings → Account type and tools → Switch to professional account** → pick **Creator** or **Business**. It's free.

### 2. Create a Meta developer app
1. Go to <https://developers.facebook.com/apps> and log in with Facebook (register as a developer if asked).
2. **Create app** → choose the use case for managing content/messaging on **Instagram** → finish the wizard.
3. In the app's left menu open **Instagram → API setup with Instagram business login**.
4. Under **Generate access tokens**, add your Instagram account and click **Generate token**.
   Log in to Instagram and allow the permissions (it needs `instagram_business_basic` and
   `instagram_business_content_publish`).
5. Copy the token. Don't share it or paste it into a chat: it can post to your account.

The app can stay in development mode: it only needs to post to your own account.

### 3. Connect the uploader
Double-click **`instagram.bat`**, paste the token (it isn't shown) and press Enter. It should say
`✓ Connected to Instagram account @yourname`. The token is saved in `instagram_token.json`
(git-ignored, like `token.json`) and renewed automatically while you keep using it.
If it's unused for 60 days it expires: generate a new one and run `instagram.bat` again.

Check it any time:
```
.venv\Scripts\python.exe instagram_upload.py --account
```

## Posting

```
.venv\Scripts\python.exe instagram_upload.py "videos\part-11" --dry-run   # check, no posting
.venv\Scripts\python.exe instagram_upload.py "videos\part-11"             # post one folder
.venv\Scripts\python.exe instagram_upload.py videos --all                 # post everything that's due
```
Or drag a video folder onto `instagram.bat`. Or ask Claude: *"Post part-11 to Instagram."*

- **Caption:** `instagram_caption.txt` in the folder if present; otherwise the YouTube
  `description.txt` with `#shorts` removed. Max 2,200 characters and 30 hashtags.
- **When:** Instagram posts are always public and the API can't schedule them. A folder with a
  future `publish_at` (the YouTube one, unless `instagram.publish_at` overrides it) is skipped
  until it's due. Run `videos --all` at or after that time, or add `--now` to post immediately.
- **Cover:** Instagram picks a frame unless you set `instagram.thumb_offset_ms` (a frame, in ms) or
  `instagram.cover_url` (a public image URL). The local `thumbnail.jpg` can't be uploaded as a cover.
- **AI label:** follows `contains_synthetic_media`, or set `instagram.is_ai_generated`.
- **Video:** `.mp4` or `.mov`; vertical 9:16 works best for Reels.
- **Limit:** 100 API posts per 24 hours.
- After posting, `instagram.json` in the folder records the link so it is never posted twice
  (`--force` to post again).

Optional `instagram` block in `metadata.json`:
```json
"instagram": {
  "caption": "Caption written for Instagram",
  "publish_at": "2026-12-22T20:00:00+05:30",
  "thumb_offset_ms": 1500,
  "collaborators": ["friend_username"],
  "is_ai_generated": true,
  "skip": false
}
```
