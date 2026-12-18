CREATE TABLE peer_messages (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL,
  sender TEXT NOT NULL,
  target TEXT NOT NULL,
  reply INTEGER NOT NULL DEFAULT 0,
  text TEXT NOT NULL,
  outcome TEXT NOT NULL
);

CREATE INDEX peer_messages_sender ON peer_messages (sender, at);
