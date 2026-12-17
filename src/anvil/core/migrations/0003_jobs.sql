CREATE TABLE jobs (
  id TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  ticket TEXT,
  status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
  brief_sha TEXT,
  brief_path TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  retired_at TEXT
);

CREATE UNIQUE INDEX jobs_active_ticket ON jobs (ticket)
  WHERE status = 'active' AND ticket IS NOT NULL;

CREATE TABLE legs (
  job TEXT NOT NULL REFERENCES jobs (id),
  seq INTEGER NOT NULL,
  repo TEXT,
  repo_path TEXT,
  branch TEXT,
  base TEXT,
  worktree TEXT,
  created_worktree INTEGER NOT NULL DEFAULT 0,
  pr_url TEXT,
  status TEXT NOT NULL CHECK (status IN ('open', 'merged', 'closed')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (job, seq)
);

CREATE TABLE attempts (
  job TEXT NOT NULL REFERENCES jobs (id),
  seq INTEGER NOT NULL,
  seat_uuid TEXT NOT NULL,
  started TEXT NOT NULL,
  ended TEXT,
  outcome TEXT NOT NULL CHECK (outcome IN ('running', 'finished', 'lost', 'reaped',
                                           'superseded')),
  handoff TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (job, seq)
);

CREATE UNIQUE INDEX attempts_one_running ON attempts (job) WHERE outcome = 'running';

CREATE TABLE ledger (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  kind TEXT NOT NULL,
  seat TEXT,
  ticket TEXT,
  detail TEXT
);

CREATE INDEX ledger_kind ON ledger (kind, at);
