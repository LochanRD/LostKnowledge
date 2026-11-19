# LostKnowledge
Access and summarize all your tiktok saved videos! Anything you saved for later, but don't want to look through again to find? Let AI find it for your!

## Status

Early development. Importing your export, fetching captions/creators, downloading favorites, local
transcription, and search across all of it work. A web UI is next. See [docs/DESIGN.md](docs/DESIGN.md).

## Quick start

1. In the TikTok app: **Settings and privacy → Account → Download your data**, choose **JSON**
   and the *Likes and Favorites* (activity) data. Download the `.zip` when it's ready.
2. Install and import:

   ```sh
   uv sync --extra transcribe      # drop --extra transcribe to skip speech-to-text
   uv run lk import ~/Downloads/TikTok_Data_XXXX.zip
   uv run lk sync            # details → download → transcribe → index; Ctrl-C and resume any time
   uv run lk search ramen seattle
   uv run lk status
   ```

   `lk sync` does favorites first (newest first), then likes. Use `--list favorites` to skip likes,
   or `--limit 50` for a quick trial. Other commands: `lk show <id>`, `lk retry`, `lk reindex`.

   Search covers captions, hashtags, creators **and what's said in the video**, and tells you
   when the words are spoken (`said at 0:13`).

### Settings (optional)

Create `~/.lostknowledge/config.toml`:

```toml
[media]
lists = ["favorites"]     # which saves to download + transcribe; add "likes" for everything
max_res = 720

[transcribe]
model = "small"           # tiny/base are faster, medium/large-v3 more accurate
device = "auto"           # auto | cpu | mps | cuda
language = ""             # "" = auto-detect

[tiktok]
cookies_from_browser = "" # off by default; e.g. "chrome" or "safari". Uses your own TikTok login
                          # for age-restricted posts. Read locally, only sent to tiktok.com.
```

After turning on cookies, run `lk retry --login-required` and then `lk sync`.

### Keeping it up to date

Request a fresh export every few weeks, then:

```sh
uv run lk import ~/Downloads/TikTok_Data_NEW.zip   # adds only new saves; never deletes
uv run lk sync
```

Everything is stored locally in `~/.lostknowledge/` (override with `--home` or `LK_HOME`).
Nothing leaves your machine.

## Development

```sh
uv sync
uv run pytest
```
