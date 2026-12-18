CREATE TABLE digest_runs (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  rows INTEGER NOT NULL,
  prompt_tokens INTEGER NOT NULL,
  called INTEGER NOT NULL,
  outcome TEXT NOT NULL CHECK (outcome IN ('quiet', 'needs', 'raw', 'dry')),
  needs INTEGER NOT NULL DEFAULT 0,
  dropped INTEGER NOT NULL DEFAULT 0,
  model TEXT NOT NULL DEFAULT '',
  tokens INTEGER NOT NULL DEFAULT 0,
  cost REAL NOT NULL DEFAULT 0,
  error TEXT NOT NULL DEFAULT '',
  event_id INTEGER
);

CREATE INDEX digest_runs_at ON digest_runs (at);

CREATE TABLE digest_said (
  subject TEXT NOT NULL,
  at TEXT NOT NULL
);

CREATE INDEX digest_said_subject ON digest_said (subject, at);
