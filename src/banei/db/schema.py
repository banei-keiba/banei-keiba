"""SQLite のスキーマと接続ヘルパー。"""

import sqlite3
from pathlib import Path

RACES_SCHEMA = """
CREATE TABLE IF NOT EXISTS races (
  race_date  TEXT NOT NULL,          -- YYYY-MM-DD
  race_no    INTEGER NOT NULL,
  name       TEXT,
  distance_m INTEGER,
  weather    TEXT,
  moisture   REAL,                   -- 馬場水分
  conditions TEXT,                   -- 条件（2026-12-28 以前は条件行の生テキスト）
  PRIMARY KEY (race_date, race_no)
);
CREATE TABLE IF NOT EXISTS results (
  race_date  TEXT NOT NULL,
  race_no    INTEGER NOT NULL,
  horse_no   INTEGER NOT NULL,
  horse_id   TEXT,                   -- 公式 CSV に無いので 2026-12-29 以降は NULL。使っていない
  bracket    INTEGER,
  finish     INTEGER,                -- 着順（数値でない場合は NULL）
  status     TEXT,                   -- 着順欄の生テキスト（取消・中止など）
  horse_name TEXT,
  affiliation TEXT,
  sex        TEXT,
  age        INTEGER,
  weight_carried INTEGER,            -- 積載重量
  jockey     TEXT,
  trainer    TEXT,
  horse_weight INTEGER,
  horse_weight_diff INTEGER,
  time_str   TEXT,
  time_sec   REAL,
  margin     TEXT,
  popularity INTEGER,
  PRIMARY KEY (race_date, race_no, horse_no)
);
CREATE TABLE IF NOT EXISTS payouts (
  race_date   TEXT NOT NULL,
  race_no     INTEGER NOT NULL,
  bet_type    TEXT NOT NULL,
  combination TEXT NOT NULL,
  amount      INTEGER,               -- 100円あたり払戻金額
  popularity  INTEGER,
  PRIMARY KEY (race_date, race_no, bet_type, combination)
);
CREATE TABLE IF NOT EXISTS scraped_days (
  race_date  TEXT PRIMARY KEY,
  n_races    INTEGER,
  scraped_at TEXT
);
"""


def connect(path: Path | str, schema: str | None = None) -> sqlite3.Connection:
    """書き込み用に接続する。schema を渡すと未作成のテーブルを作る。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=60)
    if schema:
        con.executescript(schema)
    return con
