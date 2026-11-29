"""Registry, observations and durable alert queue."""
from contextlib import contextmanager
import json
import sqlite3
import time
from pathlib import Path


def connect(path):
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS jobs(
            name TEXT PRIMARY KEY, kind TEXT NOT NULL, config TEXT NOT NULL,
            health TEXT NOT NULL DEFAULT 'unknown', detail TEXT NOT NULL DEFAULT '',
            observed REAL, heartbeat REAL NOT NULL, cursor TEXT);
        CREATE TABLE IF NOT EXISTS alerts(
            id INTEGER PRIMARY KEY, name TEXT NOT NULL REFERENCES jobs ON DELETE CASCADE,
            reason TEXT NOT NULL, created REAL NOT NULL, lease REAL NOT NULL DEFAULT 0,
            token TEXT, attempts INTEGER NOT NULL DEFAULT 0);
    """)
    return db




@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def attach(db, name, kind, config, cursor=None):
    db.execute("INSERT INTO jobs(name,kind,config,cursor,heartbeat) VALUES(?,?,?,?,?)",
               (name, kind, json.dumps(config), json.dumps(cursor), time.time()))


def observe(db, name, healthy, detail, now):
    old = db.execute("SELECT health FROM jobs WHERE name=?", (name,)).fetchone()
    state = "ok" if healthy else "failed"
    if not healthy and old["health"] != state:
        db.execute("INSERT INTO alerts(name,reason,created) VALUES(?,?,?)", (name, detail, now))
    db.execute("UPDATE jobs SET health=?,detail=?,observed=? WHERE name=?",
               (state, detail, now, name))
