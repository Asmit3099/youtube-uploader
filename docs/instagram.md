# Instagram

Publishes item folders through Instagram's official API, to as many accounts as you configure.

## What it can post

| Type | What goes in the item folder | Notes |
|---|---|---|
| **Reel** | one `.mp4`/`.mov` video | shows in the Reels tab and the profile grid. Every feed video is a Reel now |
| **Photo post** | one photo (`.jpg`, `.png`, `.webp`) | needs [photo hosting](#photo-hosting-google-drive) |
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
[instagram.travel]
username = "your_instagram_username"
token_env = "INSTAGRAM_TOKEN_MAIN"
```

`uploader.bat login instagram` lists which accounts each token reaches and whether every configured
username is among them. `uploader.bat accounts --online` also shows the posting quota.

Never paste a token into a chat: it can post to your accounts.

## Photo hosting (Google Drive)

Instagram's API takes videos straight from your computer, but photos only as a public web link
that Instagram downloads. So for each photo the uploader:
1. converts it to JPEG (the only photo format the API accepts) and fits it to the feed's allowed
   shape,
2. uploads it to a folder in your Google Drive (*Social Uploader - temporary photos*) and shares
   that one file as "anyone with the link can view",
3. gives Instagram the direct link, publishes, and **deletes the file from Drive straight away**,
   even if posting failed.

A photo is public only for the few seconds this takes. Videos never go to Drive.

The uploader asks only for the `drive.file` permission, so it can see and change **only the files it
created itself**, nothing else in your Drive.

### Set it up once (about 3 minutes)

1. **Enable the Google Drive API** in the Google Cloud project you already use for YouTube:
   https://console.cloud.google.com/apis/library/drive.googleapis.com → pick the project → **Enable**.
2. **Log in:**
   ```powershell
   uploader.bat login drive
   ```
   Your browser opens. Choose the Google account whose Drive should hold the temporary photos. It
   doesn't need to be the YouTube account. You'll see the same "unverified app" screen as for
   YouTube: **Advanced → Go to app**, then allow access to "files created by this app".
   The token is saved to `secrets/google/drive.token.json` (git-ignored).
3. **Check end to end:**
   ```powershell
   uploader.bat doctor --online
   ```
   It uploads a tiny test photo, downloads it through its public link without being logged in (as
   Instagram does), and deletes it: `✓ photo hosting (Google Drive): Drive of you@gmail.com works…`.

The folder stays in your Drive, normally empty. If a run is interrupted mid-post, a leftover photo
can stay there; delete it by hand.

Advanced (`.env`): `GOOGLE_DRIVE_FOLDER` (folder name), `GOOGLE_DRIVE_TOKEN_FILE`, and
`GOOGLE_DRIVE_PUBLIC_URL` (the link format Instagram downloads from, `{id}` = file id).

## Adding accounts

- **Same Unified-login app (easiest):** share the new Instagram account with the app in Meta's
  dashboard (usually through your business portfolio → Accounts → Instagram accounts, then assigned
  to the app). No new token is needed: the existing one reaches it once it's shared. Add an
  `[instagram.<name>]` block with the same `token_env` and run `uploader.bat init`.
- **A different app or login type:** add another variable to `.env` (`INSTAGRAM_TOKEN_SECOND=...`)
  and point the account's `token_env` at it.

## Posting

```powershell
uploader.bat stage D:\clips\ep5.mp4 --to instagram:travel                     # Reel
uploader.bat stage D:\pics\sunset.png --to instagram:travel                   # photo post
uploader.bat stage D:\pics\1.jpg D:\pics\2.jpg D:\clips\3.mp4 --to instagram:travel --name trip   # carousel
uploader.bat stage D:\pics\poster.jpg --to instagram:cooking --as story       # story
uploader.bat stage D:\pics\quote.png --to instagram:travel --as reel          # photo as a 6-second Reel

uploader.bat check instagram:travel trip        # dry run: type, files, sizes, caption
uploader.bat upload instagram:travel trip       # publish (asks first)
uploader.bat upload instagram:travel --all      # everything pending that's due
```

Or use the menu (`uploader.bat` → *Stage a file or folder*), or ask Claude:
*"Make a carousel for instagram:travel from these three files"* or *"Post this as a story on instagram:cooking"*.

- **When:** the API can't schedule, so the uploader does it from this PC (see
  [Scheduled posts](#scheduled-posts)). Without a `publish_at` an item goes live as soon as you
  upload it; `--now` posts a scheduled item straight away. Stories still disappear after 24 hours.
- **Caption** (not stories): `instagram_caption.txt`, else `instagram.caption` in metadata.json, else
  the YouTube description with `#shorts` removed. Max 2,200 characters, 30 hashtags, 20 @mentions.
- **Photo shape (posts, carousels):** the feed allows 4:5 (portrait) to 1.91:1 (landscape). Photos
  outside that are padded with black bars by default, or centre-cropped with `"fit": "crop"`.
  Carousel slides are shown in the shape of the first one. Story photos are kept whole, up to 1080×1920.
- **Reel cover:** the item's `cover.*` image if there is one, otherwise its `thumbnail.*` (the
  YouTube thumbnail). Staging a single video brings the `cover.*` / `thumbnail.*` next to it when it is
  the only video in its folder; with neither, the upload says so and Instagram picks a frame. It's turned into a 1080×1920 JPEG and hosted on Google Drive for the few
  seconds Instagram needs, like a photo. A landscape thumbnail (e.g. 1280×720) is shown whole on a
  blurred, enlarged copy of itself (`"cover_fit": "crop"` centre-crops instead, but usually cuts the
  title). For the sharpest result, add a vertical 9:16 `cover.jpg` made for Instagram: YouTube never
  uses it. Other options: `instagram.thumb_offset_ms` (a frame of the video), `instagram.cover_url`
  (a public image link), or `"cover": false` for Instagram's own pick. If the cover can't be hosted
  (photo hosting not set up, Google Drive login expired, Drive down, unreadable image), the Reel is
  still posted and Instagram picks a frame; the output says so. Photos have no such fallback. A posted Reel's cover can only be changed in the
  Instagram app.
- **AI label:** the API lets you set it on Reels only (`contains_synthetic_media` or
  `instagram.is_ai_generated`). For other types, add it in the app if needed.
- **Limits:** 100 posts per account per 24 hours (a carousel counts as one). When an account hits it, that run
  stops for that account and the rest stay in `pending/`.
- **App Review:** Meta may require it before posting for accounts with no role on the app. Posting
  to your own accounts usually works without it. If not, the error says so.

## Scheduled posts

Give the item an Instagram time in `metadata.json`:

```json
{ "instagram": { "publish_at": "2026-12-22T18:15:00+05:30" } }
```

`uploader.bat due` then posts every Instagram item whose time has come. It uploads up to 10 minutes
early and keeps the post as a ready, unpublished draft, then publishes on the minute. Turn on
background posting once, and Windows runs `due` every 5 minutes, with no window:

```powershell
uploader.bat schedule on       # or: off
uploader.bat schedule status   # on/off, and every scheduled Instagram post
uploader.bat due --dry-run     # what would go out right now
```

- Only items with their own `instagram.publish_at` are posted this way. An item staged from YouTube
  keeps YouTube's `publish_at` as its earliest time, but it isn't posted until you upload it yourself
  or give it an Instagram time.
- The PC must be on, awake and logged in at that time. If it isn't, the post goes out at the next
  check after it wakes, so it's late, not lost.
- Log: `logs/scheduler.log`. Only one run posts at a time, so a slow upload is never started twice.
- A failed post stays in `pending/` and is tried again at the next check (every 5 minutes).

## Settings in metadata.json

```json
"instagram": {
  "type": "carousel",
  "caption": "Caption written for Instagram",
  "publish_at": "2026-12-22T20:00:00+05:30",
  "collaborators": ["friend_username"],
  "alt_text": ["First photo described", "Second photo described"],
  "fit": "pad",
  "cover": "cover.jpg",
  "cover_fit": "blur",
  "share_to_feed": true,
  "is_ai_generated": true
}
```

| Key | For | Meaning |
|---|---|---|
| `type` | all | `reel`, `post`, `carousel` or `story` |
| `caption` | all but stories | the caption (or put it in `instagram_caption.txt`) |
| `publish_at` | all | goes live at this time ([Scheduled posts](#scheduled-posts)); defaults to the top-level (YouTube) `publish_at` |
| `collaborators` | posts, Reels, carousels | up to 3 usernames to invite |
| `alt_text` | photos | text for screen readers: a string for a post, a list in slide order for a carousel |
| `fit` | photo posts, carousels | `pad` (default) or `crop` for photos outside the 4:5–1.91:1 range |
| `cover` | Reels | cover image file in the folder (default: `cover.*`, else `thumbnail.*`), or `false` |
| `cover_fit` | Reels | `blur` (default) or `crop`, for covers that aren't 9:16 |
| `thumb_offset_ms`, `cover_url` | Reels | a video frame (ms), or a public image link, instead of a cover file |
| `share_to_feed` | Reels | `false` = Reels tab only, not the profile grid |
| `is_ai_generated` | Reels | AI label; defaults to `contains_synthetic_media` |

Files named `thumbnail.*`, `source.*` or `cover.*` are never posted as slides or photos. They are the YouTube thumbnail (also the default Reel cover),
the photo a Reel was made from, and a cover image.
