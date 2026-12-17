CREATE TABLE asks (
  id INTEGER PRIMARY KEY,
  seat TEXT,
  ticket TEXT,
  title TEXT NOT NULL,
  body TEXT,
  why TEXT NOT NULL,
  details TEXT,
  options TEXT NOT NULL,
  recommended INTEGER,
  links TEXT,
  importance INTEGER NOT NULL DEFAULT 2,
  urgency INTEGER NOT NULL DEFAULT 2,
  status TEXT NOT NULL CHECK (status IN ('open', 'answered', 'archived')),
  answer TEXT,
  delivery TEXT,
  source TEXT NOT NULL DEFAULT 'cli',
  key TEXT,
  supersedes INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX asks_open_key ON asks (key) WHERE status = 'open' AND key IS NOT NULL;

CREATE TABLE ask_acts (
  id INTEGER PRIMARY KEY,
  ask INTEGER NOT NULL REFERENCES asks (id),
  act TEXT NOT NULL,
  actor TEXT NOT NULL,
  detail TEXT,
  at TEXT NOT NULL
);

CREATE TRIGGER ask_acts_no_update BEFORE UPDATE ON ask_acts
BEGIN
  SELECT RAISE(ABORT, 'ask_acts is append-only');
END;

CREATE TRIGGER ask_acts_no_delete BEFORE DELETE ON ask_acts
BEGIN
  SELECT RAISE(ABORT, 'ask_acts is append-only');
END;

CREATE TABLE preauth (
  id INTEGER PRIMARY KEY,
  scope TEXT NOT NULL,
  rule TEXT NOT NULL,
  quote TEXT NOT NULL,
  granted_at TEXT NOT NULL
);

CREATE TABLE decisions (
  id INTEGER PRIMARY KEY,
  topic TEXT NOT NULL,
  decision TEXT NOT NULL,
  how_to_apply TEXT,
  quote TEXT,
  at TEXT NOT NULL
);

CREATE TABLE commands (
  idempotency_key TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  body TEXT,
  result TEXT,
  status INTEGER NOT NULL,
  at TEXT NOT NULL
);

CREATE TABLE web_links (
  code TEXT PRIMARY KEY,
  expires_at TEXT NOT NULL,
  used_at TEXT
);

CREATE TABLE board_meta (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  version INTEGER NOT NULL
);

INSERT INTO board_meta (id, version) VALUES (1, 0);

CREATE TRIGGER bump_seats_ins AFTER INSERT ON seats
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_seats_upd AFTER UPDATE OF state, note, live_status, pr_url, branch, paused,
  assistant_count, completed_at, model, account ON seats
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_seats_del AFTER DELETE ON seats
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_asks_ins AFTER INSERT ON asks
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_asks_upd AFTER UPDATE ON asks
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_pulls_ins AFTER INSERT ON pulls
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_pulls_upd AFTER UPDATE OF state, head_sha, facts, held_by ON pulls
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_reviews_ins AFTER INSERT ON reviews
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_reviews_upd AFTER UPDATE OF verdict ON reviews
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_events_ins AFTER INSERT ON events
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_switches AFTER INSERT ON switches
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER bump_switches_upd AFTER UPDATE ON switches
BEGIN UPDATE board_meta SET version = version + 1 WHERE id = 1; END;
