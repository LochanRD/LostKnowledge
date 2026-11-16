-- One row per unique video.
CREATE TABLE videos (
  video_id      TEXT PRIMARY KEY,
  url           TEXT NOT NULL,
  author        TEXT,
  author_name   TEXT,
  caption       TEXT,
  hashtags      TEXT,
  music         TEXT,
  duration_s    INTEGER,
  posted_at     TEXT,
  availability  TEXT NOT NULL DEFAULT 'unknown',
  first_seen_at TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

-- Each save of a video, per list and source.
CREATE TABLE saves (
  video_id   TEXT NOT NULL REFERENCES videos(video_id),
  list       TEXT NOT NULL,
  source     TEXT NOT NULL,
  saved_at   TEXT,
  source_ref TEXT,
  PRIMARY KEY (video_id, list, source)
);
CREATE INDEX saves_saved_at ON saves(saved_at);

-- Status of each pipeline stage, per video.
CREATE TABLE stage_status (
  video_id        TEXT NOT NULL REFERENCES videos(video_id),
  stage           TEXT NOT NULL,
  state           TEXT NOT NULL,
  attempts        INTEGER NOT NULL DEFAULT 0,
  last_error      TEXT,
  error_kind      TEXT,
  next_attempt_at TEXT,
  updated_at      TEXT NOT NULL,
  PRIMARY KEY (video_id, stage)
);
CREATE INDEX stage_status_work ON stage_status(stage, state, next_attempt_at);

CREATE TABLE transcripts (
  video_id TEXT PRIMARY KEY REFERENCES videos(video_id),
  language TEXT,
  text     TEXT NOT NULL,
  segments TEXT,
  model    TEXT NOT NULL
);

CREATE TABLE imports (
  source_ref  TEXT PRIMARY KEY,
  filename    TEXT NOT NULL,
  imported_at TEXT NOT NULL,
  counts      TEXT NOT NULL
);

CREATE VIRTUAL TABLE search USING fts5(
  video_id UNINDEXED, caption, hashtags, author, transcript,
  tokenize = 'porter unicode61'
);
