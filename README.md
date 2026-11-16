# LostKnowledge
Access and summarize all your tiktok saved videos! Anything you saved for later, but don't want to look through again to find? Let AI find it for your!

## Status

Early development. Importing your export, fetching captions/creators, and keyword search work.
Downloading videos and searching transcripts are next. See [docs/DESIGN.md](docs/DESIGN.md).

## Quick start

1. In the TikTok app: **Settings and privacy → Account → Download your data**, choose **JSON**
   and the *Likes and Favorites* (activity) data. Download the `.zip` when it's ready.
2. Install and import:

   ```sh
   uv sync
   uv run lk import ~/Downloads/TikTok_Data_XXXX.zip
   uv run lk sync            # fetch captions & creators; ~2s/video, Ctrl-C and resume any time
   uv run lk search ramen seattle
   uv run lk status
   ```

   `lk sync` does favorites first (newest first), then likes. Use `--list favorites` to skip likes,
   or `--limit 50` for a quick trial. Other commands: `lk show <id>`, `lk retry`, `lk reindex`.

Everything is stored locally in `~/.lostknowledge/` (override with `--home` or `LK_HOME`).
Nothing leaves your machine.

## Development

```sh
uv sync
uv run pytest
```
