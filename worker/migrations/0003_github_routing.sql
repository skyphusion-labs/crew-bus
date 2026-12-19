ALTER TABLE github_events ADD COLUMN route_state TEXT NOT NULL DEFAULT 'pending';
ALTER TABLE github_events ADD COLUMN route_attempts INTEGER NOT NULL DEFAULT 0;
ALTER TABLE github_events ADD COLUMN message_id TEXT;
ALTER TABLE github_events ADD COLUMN route_config TEXT;
CREATE INDEX IF NOT EXISTS github_events_pending ON github_events(route_state, route_attempts);
