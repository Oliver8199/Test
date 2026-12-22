"""SQLite 永続化。jobs には取得した事実だけを入れ、推定・評価は analyses に分ける。"""
import copy
import datetime as dt
import json
import sqlite3
from pathlib import Path

from .defaults import DEFAULT_PROFILE, DEFAULT_SETTINGS

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY, is_sample INTEGER NOT NULL DEFAULT 0,
  service TEXT NOT NULL, external_id TEXT, url TEXT, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
  skills TEXT, reward_min INTEGER, reward_max INTEGER, reward_type TEXT, stated_hours REAL,
  posted_at TEXT, deadline TEXT, applicants INTEGER, openings INTEGER,
  client_rating REAL, client_history TEXT, remote TEXT, continuous TEXT,
  closed INTEGER NOT NULL DEFAULT 0, fetched_at TEXT NOT NULL, created_at TEXT NOT NULL,
  similar_to INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
  status TEXT NOT NULL DEFAULT '未確認', applied_at TEXT, applied_text TEXT,
  user_hours REAL, contract_amount INTEGER, memo TEXT NOT NULL DEFAULT '');
CREATE UNIQUE INDEX IF NOT EXISTS jobs_ext ON jobs(is_sample, service, external_id) WHERE external_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS analyses(
  job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  score INTEGER NOT NULL, rank TEXT NOT NULL, confidence INTEGER NOT NULL,
  severe INTEGER NOT NULL, detail TEXT NOT NULL, analyzed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drafts(
  job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  body TEXT NOT NULL, engine TEXT NOT NULL, extra TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS draft_history(
  id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  body TEXT NOT NULL, engine TEXT NOT NULL, saved_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS status_history(
  id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
  old TEXT, new TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

FACT_FIELDS = ["service", "external_id", "url", "title", "body", "skills", "reward_min", "reward_max",
               "reward_type", "stated_hours", "posted_at", "deadline", "applicants", "openings",
               "client_rating", "client_history", "remote", "continuous", "closed"]


def now():
    return dt.datetime.now().isoformat(sep=" ", timespec="seconds")


def connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    return con


def backup(path, keep=7):
    """1日1回、起動時にバックアップする。"""
    path = Path(path)
    if not path.exists():
        return
    folder = path.parent / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"{path.stem}-{dt.date.today():%Y%m%d}.db"
    if not target.exists():
        src, dst = sqlite3.connect(path), sqlite3.connect(target)
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
    for old in sorted(folder.glob(f"{path.stem}-*.db"))[:-keep]:
        old.unlink()


def _load(con, key, default):
    row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
    value = copy.deepcopy(default)
    if row:
        value.update(json.loads(row["value"]))
    return value


def _save(con, key, value):
    with con:
        con.execute("INSERT INTO kv VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, json.dumps(value, ensure_ascii=False)))


def get_profile(con):
    return _load(con, "profile", DEFAULT_PROFILE)


def save_profile(con, value):
    _save(con, "profile", value)


def get_settings(con):
    return _load(con, "settings", DEFAULT_SETTINGS)


def save_settings(con, value):
    _save(con, "settings", value)
