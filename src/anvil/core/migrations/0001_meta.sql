CREATE TABLE meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

INSERT INTO meta (key, value, updated_at)
VALUES ('board_version', '0', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
