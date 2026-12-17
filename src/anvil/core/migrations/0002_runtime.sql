CREATE TABLE seats (
  uuid TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  coordinator TEXT NOT NULL DEFAULT 'default',
  job_id TEXT,
  state TEXT NOT NULL CHECK (state IN ('dispatched', 'working', 'pushed', 'pr-open', 'in-review',
                                       'merged', 'done', 'blocked', 'error')),
  note TEXT, ticket TEXT, repo TEXT, branch TEXT, base TEXT, worktree TEXT, workdir TEXT,
  pr_url TEXT, model TEXT, effort TEXT, account TEXT, profile TEXT, role TEXT,
  brief_path TEXT, brief_sha TEXT, brief_verdict TEXT, brief_override TEXT,
  pr_authorized INTEGER NOT NULL DEFAULT 0,
  paused INTEGER NOT NULL DEFAULT 0,
  wait_on TEXT,
  live_status TEXT,
  live_source TEXT,
  live_at TEXT,
  transcript_path TEXT,
  config_dir TEXT,
  assistant_count INTEGER NOT NULL DEFAULT 0,
  notified_count INTEGER NOT NULL DEFAULT 0,
  completed_at TEXT,
  started_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX seats_live_label ON seats (label) WHERE live_status IS NOT 'gone';

CREATE TABLE seat_history (
  seat TEXT NOT NULL,
  at TEXT NOT NULL,
  field TEXT NOT NULL,
  old TEXT,
  new TEXT,
  actor TEXT NOT NULL
);

CREATE INDEX seat_history_seat ON seat_history (seat, at);

CREATE TABLE hook_events (
  id INTEGER PRIMARY KEY,
  session_id TEXT NOT NULL,
  event TEXT NOT NULL,
  payload TEXT NOT NULL,
  at TEXT NOT NULL
);

CREATE INDEX hook_events_session ON hook_events (session_id, id);

CREATE TABLE messages (
  id INTEGER PRIMARY KEY,
  target TEXT NOT NULL,
  sender TEXT,
  text TEXT NOT NULL,
  relay_path TEXT,
  status TEXT NOT NULL CHECK (status IN ('held', 'typing', 'delivered', 'failed', 'expired')),
  attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT,
  deliver_after TEXT,
  expires_at TEXT,
  delivered_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX messages_held ON messages (status, target, id);

CREATE TABLE seat_readings (
  session_id TEXT PRIMARY KEY,
  at TEXT NOT NULL,
  five_hour_pct REAL,
  five_hour_resets TEXT,
  seven_day_pct REAL,
  seven_day_resets TEXT,
  context_pct REAL,
  context_tokens INTEGER,
  cost_usd REAL
);
