CREATE TABLE IF NOT EXISTS github_events (
  delivery_id TEXT PRIMARY KEY,
  body_sha256 TEXT NOT NULL UNIQUE,
  repository TEXT NOT NULL,
  pr INTEGER NOT NULL,
  event TEXT NOT NULL,
  action TEXT NOT NULL,
  actor TEXT,
  commit_sha TEXT,
  url TEXT NOT NULL,
  received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
