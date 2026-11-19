-- Local copies of the video and thumbnail (paths relative to the data directory).
ALTER TABLE videos ADD COLUMN media_path TEXT;
ALTER TABLE videos ADD COLUMN thumb_path TEXT;
ALTER TABLE videos ADD COLUMN media_bytes INTEGER;
