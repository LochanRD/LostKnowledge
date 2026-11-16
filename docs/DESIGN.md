# LostKnowledge — Design

A local, private, searchable archive of the TikToks you've saved.

## Goals

- **Find things again:** search saved videos by caption, hashtags, creator, and *what is said in the video*.
- **Local and private:** all data stays on the user's machine. No accounts, no cloud.
- **Reliable:** every step can be resumed and safely re-run. A crash or a network blip never corrupts or loses data.
- **Survive link rot:** videos get deleted or made private. Once something is archived, it stays archived.
- **Pluggable sources:** the export backfill comes first. Live capture (a scraper) plugs into the same pipeline later.

## Non-goals (for now)

- Live capture / scraper (a future source; see [Future: live capture](#future-live-capture)).
- Web UI (the CLI comes first).
- Semantic / embedding search (FTS5 first; embeddings later).
- Multi-user or hosted deployments.

---

## Architecture

```
 Sources                 Ingest                Pipeline (per video, resumable)               Search
┌──────────────┐       ┌──────────┐     ┌──────────┐   ┌─────────┐   ┌────────────┐   ┌─────────┐   ┌───────┐
│ ExportSource │──┐    │ normalize│     │ metadata │──▶│  media  │──▶│ transcribe │──▶│  index  │──▶│ FTS5  │
│  (backfill)  │  ├──▶ │  dedupe  │───▶ │ (yt-dlp) │   │(yt-dlp) │   │ (whisper)  │   │         │   │ query │
├──────────────┤  │    │  upsert  │     └──────────┘   └─────────┘   └────────────┘   └─────────┘   └───────┘
│ ScraperSource│──┘    └──────────┘
│   (future)   │
└──────────────┘
```

Three layers, each separate from the others:

1. **Sources** produce `Capture` records: "video X was saved at time T, according to source S".
   A source knows nothing about enrichment or storage.
2. **Ingest** normalizes each capture into a canonical video ID, dedupes it, and records it.
   This is the **only** way data enters the system, so every source behaves the same.
3. **Pipeline** stages enrich each video separately. Each stage reads and writes its own status,
   so stages can be run, retried, or re-run on their own.

### Core record

```python
@dataclass(frozen=True)
class Capture:
    video_id: str          # canonical numeric TikTok ID, e.g. "7234567890123456789"
    url: str               # original URL as seen by the source
    saved_at: datetime | None
    list: str              # "favorites" | "likes"  (extensible: "collection:<name>")
    source: str            # "export" | "scraper" | ...
    source_ref: str | None # e.g. export file hash, for provenance
```

**Canonical ID** is the key to dedupe. Exports use links like
`https://www.tiktokv.com/share/video/7234567890123456789/`, and other sources use
`https://www.tiktok.com/@user/video/7234567890123456789`. Both normalize to the numeric ID
(`/video/(\d+)`). Short links (`vm.tiktok.com/...`) get resolved by following the redirect at ingest time.

---

## Storage

One data directory, `~/.lostknowledge/` by default (configurable, never inside the repo):

```
~/.lostknowledge/
  lk.db                  # SQLite (WAL mode)
  exports/<sha256>/      # raw imported exports, kept immutable for re-parsing
  media/<video_id>.mp4   # downloaded video (optional, on by default)
  media/<video_id>.m4a   # extracted audio for transcription
  thumbs/<video_id>.jpg
  raw/<video_id>.info.json  # full yt-dlp metadata, kept so we can re-derive fields later
```

Rule: **keep raw inputs, derive everything else.** If a parser or schema changes, we
rebuild from `exports/` and `raw/` without hitting the network again.

### Schema (SQLite)

```sql
-- One row per unique video.
CREATE TABLE videos (
  video_id      TEXT PRIMARY KEY,
  url           TEXT NOT NULL,
  author        TEXT,
  author_name   TEXT,
  caption       TEXT,
  hashtags      TEXT,             -- space-separated, for FTS
  music         TEXT,
  duration_s    INTEGER,
  posted_at     TEXT,
  availability  TEXT NOT NULL DEFAULT 'unknown',  -- unknown | available | unavailable
  first_seen_at TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

-- Each time a video was saved, per list and source. A video can be in favorites AND likes.
CREATE TABLE saves (
  video_id   TEXT NOT NULL REFERENCES videos(video_id),
  list       TEXT NOT NULL,       -- favorites | likes | collection:<name>
  source     TEXT NOT NULL,       -- export | scraper
  saved_at   TEXT,
  source_ref TEXT,
  PRIMARY KEY (video_id, list, source)
);

-- Status of each pipeline stage, per video.
CREATE TABLE stage_status (
  video_id     TEXT NOT NULL REFERENCES videos(video_id),
  stage        TEXT NOT NULL,     -- metadata | media | transcribe | index
  state        TEXT NOT NULL,     -- pending | running | done | failed | skipped
  attempts     INTEGER NOT NULL DEFAULT 0,
  last_error   TEXT,
  error_kind   TEXT,              -- transient | permanent
  next_attempt_at TEXT,           -- for backoff
  updated_at   TEXT NOT NULL,
  PRIMARY KEY (video_id, stage)
);

CREATE TABLE transcripts (
  video_id  TEXT PRIMARY KEY REFERENCES videos(video_id),
  language  TEXT,
  text      TEXT NOT NULL,
  segments  TEXT,                 -- JSON [{start, end, text}] → lets search jump to a timestamp
  model     TEXT NOT NULL         -- e.g. "faster-whisper/small", so we can re-run with a better model
);

CREATE TABLE imports (
  source_ref  TEXT PRIMARY KEY,   -- sha256 of export file
  imported_at TEXT NOT NULL,
  counts      TEXT NOT NULL       -- JSON summary
);

-- Full-text search across everything a user might remember.
CREATE VIRTUAL TABLE search USING fts5(
  video_id UNINDEXED, caption, hashtags, author, transcript,
  tokenize = 'porter unicode61'
);

CREATE TABLE schema_version (version INTEGER NOT NULL);
```

---

## Pipeline

### Stage semantics

Every stage is a function `run(video) -> Result` with these guarantees:

- **Idempotent:** running a stage that's already `done` does nothing (unless `--force`).
- **Atomic:** files are written to a temp path and then renamed. A DB update and its status change
  happen in a single transaction.
- **Resumable:** on startup, any stage stuck in `running` (left over from a crash) goes back to `pending`.
- **Errors are classified:**
  - `transient` (timeout, 429, 5xx, unknown): retried after 1m, 4m, 16m, 64m, then given up
    (`lk retry` re-queues). A 429 also slows the whole run down.
  - `permanent` (private post/account, "video not available"): marked `failed` and the video set to
    `unavailable`. Not retried automatically (`lk retry --permanent` overrides this).
  - `unavailable` (TikTok status 10204): like permanent, but guarded by the canary check below.
- **Two-phase handlers:** `prepare()` does the slow/network work outside any transaction, and
  `apply()` writes the DB in one transaction together with the status change. A slow request never
  holds the database lock (so a future scraper can ingest at the same time), and a crash never leaves a
  half-updated video.
- **Single instance:** `lk sync` takes a lock file, so a cron run and a manual run can't overlap.
- **Dependencies:** `media` needs `metadata`, `transcribe` needs `media`, and `index` runs whenever any
  of them change. An unavailable video still gets indexed using whatever the export gave us.

| Stage | Tool | Output | Notes |
|---|---|---|---|
| `metadata` | `yt-dlp` (no download) | `videos` columns, `raw/*.info.json` (signed URLs stripped) | ~2s/video. Runs for everything first so the archive is useful quickly. Thumbnails come in M3. |
| `media` | `yt-dlp` | `media/*.mp4`, `*.m4a` | Runs early, before videos disappear. Video download can be turned off (audio only). |
| `transcribe` | `faster-whisper` (local) | `transcripts` | CPU/GPU heavy; runs separately. Model name is stored. |
| `index` | SQLite FTS5 | `search` row | Rebuilt from the tables, so it can always be regenerated. |

### Rate limiting

All network calls go through one limiter (default: ~1 request/2s with jitter, one worker at a time
for network stages). On a 429, the delay doubles for the rest of the run. Being polite matters more
than being fast: a 2,000-video backfill finishing overnight is fine.

**Circuit breakers** (so a block never silently corrupts the archive):

- 10 transient failures in a row → stop the run ("try later"); nothing is lost.
- **Canary check:** yt-dlp reports TikTok status 10204 as "Your IP address is blocked from accessing
  this post", but in practice it shows up for old, deleted posts while newer ones load fine from the
  same IP. So 10204 is treated as "unavailable", and after 8 in a row the runner re-fetches a video that
  worked earlier. If that fails too, it's a real block: the streak is put back as pending, untouched,
  and the run stops.

### Observed TikTok behavior (Nov 2026, yt-dlp 2026.10.26)

- Metadata fetch: ~1–3s per video; `description` has the full caption, `title` is truncated.
- `tags` is always empty for TikTok, so hashtags are parsed from the caption.
- `uploader` = @handle, `channel` = display name, `track`/`artist` = sound.
- 4 of the 6 oldest (2020) favorites returned 10204; one recent favorite returned an unknown
  status 10240 (cause not confirmed: possibly a photo post).
- **oEmbed is useless as a fallback:** it returns a generic embed with no title or author for every
  ID, including deleted ones.

### Ordering

The newest saves are processed first (they're the most likely to still be online and the most
relevant). Metadata runs for *all* videos before media runs for any, so search works early.

---

## Backfill: TikTok data export

### How the user gets it

TikTok app → Profile → ☰ → Settings and privacy → Account → **Download your data** →
format **JSON**. Only the activity data is needed (it contains Favorite Videos and Like List).
If the app offers custom selection, pick just that category; otherwise "all data" works too,
since the parser ignores everything else. → Request. It can take hours to days to be ready, and the
download link expires after a few days.

### Parsing

The export is a `.zip` containing a single `user_data_tiktok.json`. Verified structure (Nov 2026
export, "Likes and Favorites" category selected):

```
Likes and Favorites
├─ Favorite Videos      → FavoriteVideoList[]      {Date, Link}   ← capitalized keys
├─ Like List            → ItemFavoriteList[]       {date, link}   ← lowercase keys
├─ Favorite Collection  → FavoriteCollectionList[] {Date, FavoriteCollection}  (collection NAMES only)
├─ Favorite Sounds / Hashtags / Effects / ...      (ignored)
└─ Collection           → {}
```

- `Date`: `YYYY-MM-DD HH:MM:SS`, **UTC** (some timestamps are later than the local time of the
  download). Stored as UTC ISO-8601.
- `Link`: `https://www.tiktokv.com/share/video/<numeric id>/`; the ID is parsed directly.
- **The Like List is capped at the 6,000 most recent likes.** The sample export had exactly 6,000,
  going back only ~11 months, while favorites went back 6 years. Favorites look uncapped.
  `lk import` warns when it sees exactly 6,000 likes.
- **Collections:** the export only lists collection names, not which videos are in them. Getting
  collection membership needs the future scraper source.
- A full ("all data") export probably nests this section under a parent key (e.g. `Your Activity`),
  which is why the parser searches for sections instead of using fixed paths.

Sample: 1,364 favorites + 6,000 likes, with 374 videos in both → **6,990 unique videos**.
At ~1 request per 2s, metadata alone takes about 4 hours, so the pipeline must be resumable and
should process **favorites before likes** (favorites are deliberate saves; likes are a weaker signal).
Which lists go to `media`/`transcribe` is configurable (default: favorites only; likes get
metadata and search).

Because TikTok renames keys between versions, the parser must:

1. Accept `.zip` or `.json`.
2. Find sections by **searching for known key aliases** (case-insensitive, tolerating spaces) rather
   than hard-coded paths, and match entry fields case-insensitively (`Date`/`date`, `Link`/`link`).
3. Fail loudly with a helpful message if no recognized section is found, and log the top-level keys
   it saw so users can file an issue.
4. Be tested against fixture files for each known format version (anonymized samples in `tests/fixtures/`).

> ⚠️ The exact key paths need to be checked against a real current export before the parser is finalized.

### Re-importing

Importing the same file twice does nothing (dedupe by sha256). Importing a newer export adds
only the new saves. Saves that are missing from a newer export are **not deleted**, because
un-saving on TikTok shouldn't erase your archive. (A future option could flag them as `unsaved`.)

---

## CLI

```
lk import <export.zip|json>     # ingest captures from an export
lk sync [--stage S] [--limit N] # run pending pipeline stages (resumable; Ctrl-C safe)
lk status                       # counts per stage/state, failures, disk usage
lk search "<query>" [--list favorites] [--author X]   # FTS5 search, with snippet + timestamp
lk show <video_id>              # everything known about one video
lk retry [--permanent]          # reset failed stages
lk reindex                      # rebuild FTS from tables
```

`lk sync` is the only command that does slow or network work, and it can always be stopped and resumed.

---

## Tech choices

| Concern | Choice | Why |
|---|---|---|
| Language | Python 3.11+ | yt-dlp, whisper, and sqlite are all first-class in Python |
| Packaging | `uv` + `pyproject.toml` | Fast, simple install for contributors (`uv tool install lostknowledge`) |
| CLI | Typer | Typed, auto help |
| DB | stdlib `sqlite3`, WAL, plain SQL migrations | Zero dependencies; one portable file |
| Fetch/download | `yt-dlp` (as a library) | Maintained, already handles TikTok's changes |
| Transcription | `faster-whisper` (optional extra) | Local, fast on CPU; heavy dependency kept optional |
| Tests | pytest, fixture exports, mocked yt-dlp | Network-free CI |

Package layout:

```
src/lostknowledge/
  cli.py
  config.py
  db.py               # connection, migrations
  models.py           # Capture, enums
  ids.py              # URL → canonical video_id
  ingest.py           # Capture → videos/saves/stage_status
  sources/
    base.py           # Source protocol: iter_captures() -> Iterator[Capture]
    export.py         # TikTok data export parser
  pipeline/
    runner.py         # picks pending work, backoff, crash recovery
    metadata.py
    media.py
    transcribe.py
    index.py
  search.py
migrations/
tests/
```

---

## Future: live capture

A `ScraperSource` will implement the same `Source` protocol and call `ingest()`. Nothing
downstream changes. Requirements to keep in mind now:

- `Capture.source = "scraper"`. Provenance per source is already kept in `saves`.
- Incremental: stop paging once it reaches a video it has already ingested (needs a quick
  "seen?" lookup, which `videos` already gives us).
- May produce richer data than the export (caption, author) and could pre-fill `metadata`.
- Probably long-running (scheduled or daemon). The pipeline runner must tolerate ingest
  happening at the same time as `sync` (SQLite WAL + short transactions).
- Collections: the export has collection names but not which videos are in them, so the scraper is
  the only way to get that. `saves.list` already supports `collection:<name>`.
- Likes older than the export's 6,000-like cap can only be recovered by the scraper.
- Auth/session handling stays inside the scraper source, never in core.

## Milestones

1. ✅ **M1: Import:** project scaffold, schema/migrations, URL→ID, export parser + fixtures, `lk import`, `lk status`.
2. ✅ **M2: Metadata + search:** pipeline runner, `metadata` stage, FTS index, `lk search`, `lk show`, `lk retry`, `lk reindex`.
3. **M3: Media + transcripts:** `media` and `transcribe` stages; transcripts in search with timestamps.
4. **M4: Polish for OSS:** README, install docs, `lk retry`, CI.
5. **Later:** web UI, embeddings, LLM summaries, scraper source.
