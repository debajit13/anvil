CREATE TABLE heavy_runs (
  id INTEGER PRIMARY KEY,
  command TEXT NOT NULL,
  seat TEXT,
  slot INTEGER,
  queued_at TEXT NOT NULL,
  started_at TEXT,
  ended_at TEXT,
  waited_s REAL,
  ran_s REAL,
  exit_code INTEGER,
  outcome TEXT NOT NULL CHECK (outcome IN ('waiting', 'running', 'done', 'failed',
                                           'timed_out', 'no_slot', 'stopped'))
);

CREATE INDEX heavy_runs_queued ON heavy_runs (queued_at);
