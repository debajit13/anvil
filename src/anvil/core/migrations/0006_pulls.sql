CREATE TABLE pulls (
  url TEXT PRIMARY KEY,
  repo TEXT NOT NULL,
  number INTEGER NOT NULL,
  head_sha TEXT,
  state TEXT,
  etag TEXT,
  facts TEXT,
  source TEXT NOT NULL DEFAULT 'leg',
  checked_at TEXT,
  read_at TEXT,
  held_by TEXT,
  hold_reason TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE pr_seen (
  url TEXT NOT NULL,
  item_key TEXT NOT NULL,
  at TEXT NOT NULL,
  PRIMARY KEY (url, item_key)
);

CREATE TABLE pr_inbox (
  id INTEGER PRIMARY KEY,
  url TEXT NOT NULL,
  kind TEXT NOT NULL,
  line TEXT NOT NULL,
  at TEXT NOT NULL,
  acked_at TEXT
);

CREATE INDEX pr_inbox_open ON pr_inbox (acked_at, at);

CREATE TABLE pr_notes (
  id INTEGER PRIMARY KEY,
  url TEXT NOT NULL,
  seat TEXT NOT NULL,
  need TEXT NOT NULL,
  head_sha TEXT NOT NULL,
  text TEXT NOT NULL,
  status TEXT NOT NULL,
  at TEXT NOT NULL,
  UNIQUE (url, need, head_sha)
);

CREATE TABLE rebuilds (
  url TEXT NOT NULL,
  head_sha TEXT NOT NULL,
  at TEXT NOT NULL,
  result TEXT,
  PRIMARY KEY (url, head_sha)
);

CREATE TABLE merges (
  id INTEGER PRIMARY KEY,
  url TEXT NOT NULL,
  head_sha TEXT,
  decision TEXT NOT NULL CHECK (decision IN ('merged', 'refused', 'failed', 'dry-run')),
  unmet TEXT,
  at TEXT NOT NULL,
  by TEXT NOT NULL
);

CREATE TABLE reviews (
  id INTEGER PRIMARY KEY,
  url TEXT NOT NULL,
  head_sha TEXT NOT NULL,
  round INTEGER NOT NULL,
  model TEXT,
  verdict TEXT NOT NULL CHECK (verdict IN ('queued', 'running', 'pass', 'changes', 'error',
                                           'skipped', 'waiting')),
  summary TEXT,
  findings TEXT,
  review_id TEXT,
  status_id TEXT,
  tokens INTEGER,
  cost REAL,
  attempts INTEGER NOT NULL DEFAULT 0,
  pid INTEGER,
  error TEXT,
  started_at TEXT,
  ended_at TEXT,
  created_at TEXT NOT NULL,
  UNIQUE (url, head_sha)
);

CREATE TABLE switches (
  name TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  at TEXT NOT NULL,
  by TEXT
);
