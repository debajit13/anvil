CREATE TABLE events (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT 'coordinator',
  source TEXT NOT NULL,
  kind TEXT NOT NULL,
  key TEXT NOT NULL,
  text TEXT NOT NULL,
  verdict TEXT NOT NULL CHECK (verdict IN ('wake', 'digest', 'log')),
  repeats INTEGER NOT NULL DEFAULT 0,
  last_seen TEXT NOT NULL,
  batch TEXT,
  acked_at TEXT
);

CREATE INDEX events_pending ON events (role, verdict, acked_at, id);
CREATE INDEX events_dedupe ON events (source, kind, key, ts);
CREATE INDEX events_batch ON events (batch);

CREATE TABLE batches (
  id TEXT PRIMARY KEY,
  role TEXT NOT NULL,
  created_at TEXT NOT NULL,
  printed_at TEXT,
  acked_at TEXT
);

CREATE TABLE waits (
  role TEXT PRIMARY KEY,
  holder_pid INTEGER NOT NULL,
  holder_coord TEXT,
  started_at TEXT NOT NULL
);

CREATE TABLE producer_progress (
  name TEXT PRIMARY KEY,
  value TEXT,
  last_ok TEXT,
  last_error TEXT,
  failures INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE heartbeats (
  loop TEXT PRIMARY KEY,
  at TEXT NOT NULL,
  ok INTEGER NOT NULL,
  error TEXT,
  failures INTEGER NOT NULL DEFAULT 0,
  ticks INTEGER NOT NULL DEFAULT 0,
  last_ok TEXT,
  pid INTEGER
);

CREATE TABLE seat_watch (
  uuid TEXT PRIMARY KEY,
  waiting_ticks INTEGER NOT NULL DEFAULT 0,
  waiting_since TEXT,
  waiting_told_at TEXT,
  idle_ticks INTEGER NOT NULL DEFAULT 0,
  error_record TEXT,
  error_told INTEGER NOT NULL DEFAULT 0,
  moved_at TEXT,
  broken_told INTEGER NOT NULL DEFAULT 0,
  draft_since TEXT,
  draft_told INTEGER NOT NULL DEFAULT 0,
  gone_told INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE coordinators (
  generation INTEGER PRIMARY KEY,
  uuid TEXT NOT NULL UNIQUE,
  tmux_session TEXT NOT NULL,
  started_at TEXT NOT NULL,
  retired_at TEXT
);
