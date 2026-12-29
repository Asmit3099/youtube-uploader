# Configuration

Two files, both git-ignored, each with a committed template:

| File | Holds | Template |
|---|---|---|
| `.env` | paths, credentials, API settings | `.env.example` |
| `config/accounts.toml` | your accounts per platform | `config/accounts.example.toml` |

Environment variables override `.env`, so a CI job or a second machine can set them without a file.
`uploader.bat --env-file other.env ...` uses another file.

## .env

| Variable | Default | Meaning |
|---|---|---|
| `UPLOADER_MEDIA_ROOT` | `media` | root of the queues |
| `UPLOADER_SECRETS_DIR` | `secrets` | OAuth tokens and other credential files |
| `UPLOADER_LOG_DIR` | `logs` | `uploader.log` (rotated, 5 × 1 MB) |
| `UPLOADER_UPLOAD_LOG` | `upload_log.txt` | one line per upload or post, YouTube and Instagram: time, platform, channel or page, item, link or error |
| `UPLOADER_ACCOUNTS_FILE` | `config/accounts.toml` | the accounts file |
| `YOUTUBE_CLIENT_SECRET_FILE` | `secrets/youtube/client_secret.json` | Google OAuth client, shared by all channels and the Drive login |
| `META_GRAPH_API_VERSION` | `v27.0` | Instagram API version |
| `INSTAGRAM_TOKEN_*` | | Instagram tokens; any name, referenced from accounts.toml |
| `GOOGLE_DRIVE_TOKEN_FILE` | `secrets/google/drive.token.json` | Google Drive login for Instagram photo hosting ([setup](instagram.md#photo-hosting-google-drive)) |
| `GOOGLE_DRIVE_FOLDER` | `Social Uploader - temporary photos` | Drive folder for the temporary photos |
| `GOOGLE_DRIVE_PUBLIC_URL` | `https://drive.usercontent.google.com/download?id={id}&export=view` | link format Instagram downloads from |

Relative paths are relative to the project folder. Media can live elsewhere, e.g.
`UPLOADER_MEDIA_ROOT=E:\Videos\queues`.

## config/accounts.toml

```toml
[defaults]                       # account used when a target names only the platform
youtube = "cooking"
instagram = "travel"

[youtube.cooking]                  # target youtube:cooking  →  media/youtube/cooking/
label = "Cooking"
channel = "My channel"   # shown in listings
token_file = "secrets/youtube/cooking.token.json"   # optional; this is the default

[instagram.travel]                 # target instagram:travel  →  media/instagram/travel/
username = "your_instagram_username"
token_env = "INSTAGRAM_TOKEN_MAIN"   # the .env variable with a token that reaches this account

[instagram.cooking]
username = "the_cooking_username"
token_env = "INSTAGRAM_TOKEN_MAIN"   # one Unified-login token can serve several accounts
```

- Account names: lower-case letters, digits, `-`, `_`. They name the queue folders.
- `enabled = false` hides an account without deleting it.
- With one account on a platform it's the default automatically.
- An Instagram target also matches the username: `instagram:@your_instagram_username`.

### Adding an account

- **YouTube channel:** add `[youtube.<name>]`, run `uploader.bat login youtube:<name>` and log in
  with the Google account that owns that channel (pick the channel if Google asks). Same client secret.
- **Instagram account:** share it with your Meta app (see [instagram.md](instagram.md)), add
  `[instagram.<name>]` with its username and token variable, then `uploader.bat login instagram:<name>`.

Then `uploader.bat init` creates its queue folders.

## Queues

```
media/<platform>/<account>/pending/<item>/    waiting to be uploaded
media/<platform>/<account>/uploaded/<item>/   live; holds the receipt with the link
```

After a successful upload the item folder moves from `pending/` to `uploaded/`, so a folder never
goes up twice. The receipt (`uploaded.json` for YouTube, `instagram.json` for Instagram) is also
checked, so an item that somehow stays in `pending/` with a receipt is skipped and moved.
`--force` uploads again on purpose.

## Item folders

```
part-11/
  video.mp4               the media: a video (.mp4/.mov for Instagram), a photo, or for an
                          Instagram carousel several files posted in name order (01-a.jpg, 02-b.mp4)
  metadata.json           details (copy metadata.example.json)
  description.txt         optional: long YouTube description
  thumbnail.jpg           optional: YouTube thumbnail, also the default Instagram Reel cover
  cover.jpg               optional: vertical 9:16 Instagram Reel cover (never used on YouTube)
  instagram_caption.txt   optional: Instagram caption (default: description with #shorts removed)
```

`metadata.json` fields: see [youtube.md](youtube.md#metadatajson-fields) and
[instagram.md](instagram.md#settings-in-metadatajson). One folder can be staged into a YouTube and an
Instagram queue; each platform reads the fields it needs.
