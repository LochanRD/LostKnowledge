# LostKnowledge
Access and summarize all your tiktok saved videos! Anything you saved for later, but don't want to look through again to find? Let AI find it for your!

## Status

Early development. Importing your export, fetching captions/creators, downloading favorites, local
transcription, search across all of it, and a local web UI work. See [docs/DESIGN.md](docs/DESIGN.md).

## Quick start

```sh
uv sync --extra transcribe      # drop --extra transcribe to skip speech-to-text
uv run lk serve                 # opens http://localhost:8765
```

The app walks you through it: request your data from TikTok, drop the export file in, and press
**Start processing**. Your favorites appear as they're processed (details → download →
transcription), and you can stop and resume anytime. Later, use **Import** in the top bar to add a
newer export.

Search covers captions, hashtags, creators **and what's said in the video**; opening a result
starts the video where the words are spoken.

### Command line

Everything the app does is also available in the terminal:

```sh
uv run lk import ~/Downloads/TikTok_Data_XXXX.zip
uv run lk sync --list favorites   # Ctrl-C and resume any time; --limit 50 for a quick trial
uv run lk search ramen seattle
uv run lk status
```

The CLI also handles likes (`lk sync` without `--list`), which the web app leaves out. Other
commands: `lk show <id>`, `lk retry`, `lk reindex`. A sync started in the terminal and one started
in the app can't run at the same time.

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

### Web UI

`lk serve` opens a local web app for your **favorites** (likes stay available in the CLI): search
as you type, filter by creator, and play your downloaded copies. Results from transcripts show when the words are spoken, and opening one starts
the video right there. It only listens on `127.0.0.1` and rejects requests for any other host name,
so nothing on your network (or a malicious website) can reach it.

## Development

```sh
uv sync --extra transcribe
uv run pytest
```

The frontend lives in `web/` (React + TypeScript + Vite). Its production build is committed to
`src/lostknowledge/web/static/`, so users don't need Node. While working on it:

```sh
uv run lk serve --no-open          # API on :8765
cd web && npm install && npm run dev   # UI on :5173 with hot reload, proxying /api
npm run build                      # rebuild the bundled UI before committing
```

## License

MIT. See [LICENSE](LICENSE).
