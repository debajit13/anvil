CREATE TABLE reviews_by_round (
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
  UNIQUE (url, head_sha, round)
);

INSERT INTO reviews_by_round SELECT id, url, head_sha, round, model, verdict, summary, findings,
  review_id, status_id, tokens, cost, attempts, pid, error, started_at, ended_at, created_at
  FROM reviews;

DROP TABLE reviews;

ALTER TABLE reviews_by_round RENAME TO reviews;
