# Instagram Reels

Posts item folders as Reels through Instagram's official API, to as many accounts as you configure.

## One-time setup

### 1. Every Instagram account must be a professional account
In the Instagram app: **Settings → Account type and tools → Switch to professional account** →
**Creator** or **Business** (free). Personal accounts can't post through the API.

### 2. Get a token from your Meta app

| Token starts with | Where it comes from | Accounts | Expires |
|---|---|---|---|
| `EAA…` | Use cases → Instagram → **API setup with Unified login** → Generate token | every account shared with the app | never |
| `IG…`  | **API setup with Instagram login** (older apps only) | one | 60 days, renewed automatically while used |
| `EAA…` | **API setup with Facebook login** (needs a linked Facebook Page) | accounts on your Pages | depends |

Meta apps created since late 2026 offer only Unified and Facebook login. The use case needs
`instagram_basic` + `instagram_content_publish` (or `instagram_business_basic` +
`instagram_business_content_publish` for Instagram login).

### 3. Put it in .env and map accounts

```
# .env
INSTAGRAM_TOKEN_MAIN=EAA...
```
```toml
# config/accounts.toml
[instagram.rhea]
username = "your_instagram_username"
token_env = "INSTAGRAM_TOKEN_MAIN"
```

`uploader.bat login instagram` lists which accounts each token reaches and whether every configured
username is among them. `uploader.bat accounts --online` also shows the posting quota.

Never paste a token into a chat: it can post to your accounts.

## Adding accounts

- **Same Unified-login app (easiest):** share the new Instagram account with the app in Meta's
  dashboard (usually through your business portfolio → Accounts → Instagram accounts, then assigned
  to the app). No new token is needed: the existing one reaches it once it's shared. Add an
  `[instagram.<name>]` block with the same `token_env` and run `uploader.bat init`.
- **A different app or login type:** add another variable to `.env` (`INSTAGRAM_TOKEN_SECOND=...`)
  and point the account's `token_env` at it.

## Posting

```powershell
uploader.bat stage D:\clips\ep5.mp4 --to instagram:rhea      # or a folder, or an image
uploader.bat check instagram:rhea ep5                        # dry run
uploader.bat upload instagram:rhea ep5
uploader.bat upload instagram:rhea --all                     # everything pending that's due
```

- **When:** Instagram posts are always public and the API can't schedule them. An item with a future
  `publish_at` is skipped until it's due: run `upload ... --all` at or after that time, or add
  `--now` to post immediately.
- **Caption:** `instagram_caption.txt`, else `instagram.caption` in metadata.json, else the YouTube
  description with `#shorts` removed. Max 2,200 characters, 30 hashtags, 20 @mentions.
- **Cover:** Instagram picks a frame unless you set `instagram.thumb_offset_ms` or
  `instagram.cover_url` (a public image URL); a local `thumbnail.jpg` can't be used.
- **Images:** the API can't upload local images, so `stage` turns an image into a 6-second
  1080×1920 Reel (`--seconds` to change).
- **Limits:** 100 posts per account per 24 h. When one account hits it, that run stops for that
  account; items stay in `pending/`.
- **App Review:** Meta may require it before posting for accounts with no role on the app. Posting
  to your own accounts usually works without it; if not, the error says so.

## Settings in metadata.json

```json
"instagram": {
  "caption": "Caption written for Instagram",
  "publish_at": "2026-12-22T20:00:00+05:30",
  "thumb_offset_ms": 1500,
  "collaborators": ["friend_username"],
  "is_ai_generated": true
}
```
`publish_at` defaults to the top-level (YouTube) one; `is_ai_generated` defaults to
`contains_synthetic_media`.
