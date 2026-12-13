# Instagram

Publishes item folders through Instagram's official API, to as many accounts as you configure.

## What it can post

| Type | What goes in the item folder | Notes |
|---|---|---|
| **Reel** | one `.mp4`/`.mov` video | shows in the Reels tab and the profile grid. Every feed video is a Reel now |
| **Photo post** | one photo (`.jpg`, `.png`, `.webp`) | needs [photo hosting](#photo-hosting-cloudflare-r2) |
| **Carousel** | 2–20 photos and/or videos, posted in file-name order (`01-…`, `02-…`) | one caption for the whole carousel. Photos need photo hosting |
| **Story** | one photo or video | no caption, stickers, links or music through the API. A photo needs photo hosting |

The type is set by `instagram.type` in `metadata.json`. If it isn't set, it's worked out from the
files: one video is a Reel, one photo is a post, several files are a carousel. A story has to be asked for:
`stage ... --as story`, or `"type": "story"`.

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

## Photo hosting (Cloudflare R2)

Instagram's API takes videos straight from your computer, but photos only as a public web link
that Instagram downloads. So for each photo the uploader:
1. converts it to JPEG (the only photo format the API accepts) and fits it to the feed's allowed
   shape,
2. puts it in your R2 bucket under a random, unguessable name (`ig-temp/<random>/…`),
3. gives Instagram the link, publishes, and **deletes the photo from R2 straight away**, even if
   posting failed.

A photo is public only for the few seconds this takes. Videos never go to R2.

### Set it up once (about 10 minutes)

1. **Turn on R2.** Log in at https://dash.cloudflare.com → **R2 Object Storage**. Cloudflare asks for a
   payment method before turning on R2, even on the free plan (10 GB free a month; this use stays
   far below it).
2. **Create a bucket**, e.g. `ig-uploads` (location: Automatic).
3. **Make it public.** Open the bucket → **Settings** → **Public access** → **R2.dev subdomain** →
   **Allow**. Copy the URL it shows (`https://pub-….r2.dev`). You can connect a custom domain
   instead; then use that URL.
4. **Create an API token.** Go to R2 → **Manage API tokens** (or **API** → *Manage API tokens*) →
   **Create API token**:
   - Permissions: **Object Read & Write**.
   - Specify bucket: only `ig-uploads`.
   
   Copy the **Access Key ID** and **Secret Access Key**. Cloudflare shows the secret only once.
   Your **Account ID** is on the R2 overview page.
5. **Optional safety net:** bucket → **Settings** → **Object lifecycle rules** → add a rule to
   delete objects with prefix `ig-temp/` after 1 day. This catches a photo left behind if the
   computer shuts down mid-post.
6. Fill in `.env` yourself (never paste the keys into a chat):
   ```
   R2_ACCOUNT_ID=...
   R2_ACCESS_KEY_ID=...
   R2_SECRET_ACCESS_KEY=...
   R2_BUCKET=ig-uploads
   R2_PUBLIC_URL=https://pub-xxxxxxxx.r2.dev
   ```
7. Check: `uploader.bat doctor --online`. It uploads a tiny test file, reads it back through
   the public link and deletes it: `✓ photo hosting (R2): bucket ig-uploads works…`.

Cloudflare rate-limits the `r2.dev` address and doesn't recommend it for production. For a few posts a day it's
fine. If Instagram ever reports *"Media download has failed"*, connect a custom domain to the
bucket and use it as `R2_PUBLIC_URL`.

## Adding accounts

- **Same Unified-login app (easiest):** share the new Instagram account with the app in Meta's
  dashboard (usually through your business portfolio → Accounts → Instagram accounts, then assigned
  to the app). No new token is needed: the existing one reaches it once it's shared. Add an
  `[instagram.<name>]` block with the same `token_env` and run `uploader.bat init`.
- **A different app or login type:** add another variable to `.env` (`INSTAGRAM_TOKEN_SECOND=...`)
  and point the account's `token_env` at it.

## Posting

```powershell
uploader.bat stage D:\clips\ep5.mp4 --to instagram:rhea                     # Reel
uploader.bat stage D:\pics\sunset.png --to instagram:rhea                   # photo post
uploader.bat stage D:\pics\1.jpg D:\pics\2.jpg D:\clips\3.mp4 --to instagram:rhea --name trip   # carousel
uploader.bat stage D:\pics\poster.jpg --to instagram:coach --as story       # story
uploader.bat stage D:\pics\quote.png --to instagram:rhea --as reel          # photo as a 6-second Reel

uploader.bat check instagram:rhea trip        # dry run: type, files, sizes, caption
uploader.bat upload instagram:rhea trip       # publish (asks first)
uploader.bat upload instagram:rhea --all      # everything pending that's due
```

Or use the menu (`uploader.bat` → *Stage a file or folder*), or ask Claude:
*"Make a carousel for instagram:rhea from these three files"* or *"Post this as a story on instagram:coach"*.

- **When:** Instagram posts go public straight away and the API can't schedule them. An item with a future
  `publish_at` is skipped until it's due: run `upload ... --all` at or after that time, or add
  `--now` to post immediately. This applies to stories too, which disappear after 24 hours as usual.
- **Caption** (not stories): `instagram_caption.txt`, else `instagram.caption` in metadata.json, else
  the YouTube description with `#shorts` removed. Max 2,200 characters, 30 hashtags, 20 @mentions.
- **Photo shape (posts, carousels):** the feed allows 4:5 (portrait) to 1.91:1 (landscape). Photos
  outside that are padded with black bars by default, or centre-cropped with `"fit": "crop"`.
  Carousel slides are shown in the shape of the first one. Story photos are kept whole, up to 1080×1920.
- **Reel cover:** Instagram picks a frame unless you set `instagram.thumb_offset_ms` or
  `instagram.cover_url` (a public image URL). A local `thumbnail.jpg` isn't used.
- **AI label:** the API lets you set it on Reels only (`contains_synthetic_media` or
  `instagram.is_ai_generated`). For other types, add it in the app if needed.
- **Limits:** 100 posts per account per 24 hours (a carousel counts as one). When an account hits it, that run
  stops for that account and the rest stay in `pending/`.
- **App Review:** Meta may require it before posting for accounts with no role on the app. Posting
  to your own accounts usually works without it. If not, the error says so.

## Settings in metadata.json

```json
"instagram": {
  "type": "carousel",
  "caption": "Caption written for Instagram",
  "publish_at": "2026-12-22T20:00:00+05:30",
  "collaborators": ["friend_username"],
  "alt_text": ["First photo described", "Second photo described"],
  "fit": "pad",
  "thumb_offset_ms": 1500,
  "share_to_feed": true,
  "is_ai_generated": true
}
```

| Key | For | Meaning |
|---|---|---|
| `type` | all | `reel`, `post`, `carousel` or `story` |
| `caption` | all but stories | the caption (or put it in `instagram_caption.txt`) |
| `publish_at` | all | not posted before this time; defaults to the top-level (YouTube) `publish_at` |
| `collaborators` | posts, Reels, carousels | up to 3 usernames to invite |
| `alt_text` | photos | text for screen readers: a string for a post, a list in slide order for a carousel |
| `fit` | photo posts, carousels | `pad` (default) or `crop` for photos outside the 4:5–1.91:1 range |
| `thumb_offset_ms`, `cover_url` | Reels | cover frame, or a public cover image |
| `share_to_feed` | Reels | `false` = Reels tab only, not the profile grid |
| `is_ai_generated` | Reels | AI label; defaults to `contains_synthetic_media` |

Files named `thumbnail.*`, `source.*` or `cover.*` are never posted. They are the YouTube thumbnail,
the photo a Reel was made from, and a cover image.
