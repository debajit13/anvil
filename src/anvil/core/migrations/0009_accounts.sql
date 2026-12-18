CREATE TABLE account_readings (
  id INTEGER PRIMARY KEY,
  profile TEXT NOT NULL,
  at TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('ok', 'unreadable', 'logged_out')),
  source TEXT NOT NULL,
  five_hour_pct REAL,
  five_hour_resets TEXT,
  seven_day_pct REAL,
  seven_day_resets TEXT
);

CREATE INDEX account_readings_profile_at ON account_readings (profile, at);

CREATE TABLE account_probes (
  profile TEXT PRIMARY KEY,
  uuid TEXT NOT NULL,
  started_at TEXT NOT NULL
);

CREATE TABLE pool (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  verdict TEXT NOT NULL CHECK (verdict IN ('ok', 'lean', 'stop', 'unknown')),
  pace REAL,
  burn REAL,
  cap INTEGER,
  live INTEGER NOT NULL,
  detail TEXT NOT NULL
);

CREATE TRIGGER bump_account_readings AFTER INSERT ON account_readings
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_pool AFTER INSERT ON pool
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;

ALTER TABLE coordinators ADD COLUMN account TEXT;
