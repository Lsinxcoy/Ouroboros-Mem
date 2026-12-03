"""SQLite DDL。"""

DDL = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS items (
  id             TEXT PRIMARY KEY,
  kind           TEXT NOT NULL,
  content        TEXT NOT NULL,
  structured     TEXT,
  source_type    TEXT NOT NULL,
  authority      TEXT NOT NULL DEFAULT 'unknown',
  provenance     TEXT,
  tainted        INTEGER NOT NULL DEFAULT 0,
  source_ref     TEXT,
  source_trust   REAL NOT NULL,
  tier           TEXT NOT NULL,
  importance     REAL NOT NULL,
  importance_llm REAL,
  confidence     REAL NOT NULL,
  created_at     REAL NOT NULL,
  last_access    REAL NOT NULL,
  access_count   INTEGER NOT NULL DEFAULT 0,
  decay_rate     REAL NOT NULL,
  negative       INTEGER NOT NULL DEFAULT 0,
  hash           TEXT NOT NULL,
  archived_at    REAL,
  compiled_at    REAL,
  split          TEXT NOT NULL DEFAULT 'dev',
  valid_from     REAL,
  valid_to       REAL,
  depth          TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_items_hash ON items(hash);
CREATE INDEX IF NOT EXISTS ix_items_kind ON items(kind);
CREATE INDEX IF NOT EXISTS ix_items_created ON items(created_at);
CREATE INDEX IF NOT EXISTS ix_items_split ON items(split);
CREATE INDEX IF NOT EXISTS ix_items_tier ON items(tier);
CREATE INDEX IF NOT EXISTS ix_items_kind_tier ON items(kind, tier);
CREATE INDEX IF NOT EXISTS ix_items_metric ON items(json_extract(structured,'$.metric'));

CREATE TABLE IF NOT EXISTS refs (
  from_id    TEXT NOT NULL,
  to_id      TEXT NOT NULL,
  relation   TEXT NOT NULL,
  weight     REAL DEFAULT 0.02,
  valid_from REAL,
  valid_to   REAL,
  PRIMARY KEY (from_id, to_id, relation)
);

CREATE TABLE IF NOT EXISTS episodes (
  id TEXT PRIMARY KEY, start_ts REAL NOT NULL, end_ts REAL
);

CREATE TABLE IF NOT EXISTS chunks (
  id TEXT PRIMARY KEY, episode_id TEXT NOT NULL,
  start_ts REAL NOT NULL, end_ts REAL NOT NULL, summary TEXT
);

CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL, action TEXT NOT NULL,
  target TEXT, detail TEXT
);
"""
