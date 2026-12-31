"""Single-host SQLite storage, including migration from the original tasks table."""
import os
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

DB = Path(os.getenv("PERSONALAI_DB", "tasks.db"))
JOURNAL = DB.with_suffix(".deletions")
LEASE = 900
MAX_TRIES = 3


@contextmanager
def db(write=False, path=None):
    c = sqlite3.connect(path or DB, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c:
            if write:
                c.execute("BEGIN IMMEDIATE")
            yield c
    finally:
        c.close()


def migrate():
    with db(True) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, prompt TEXT NOT NULL, status TEXT NOT NULL,
            created REAL NOT NULL, lease REAL, claim TEXT, result TEXT)""")
        columns = {r["name"] for r in c.execute("PRAGMA table_info(tasks)")}
        additions = dict(record_id="TEXT", version="INTEGER", quote="TEXT",
                         attempts="INTEGER NOT NULL DEFAULT 0",
                         available="REAL NOT NULL DEFAULT 0",
                         receipt="TEXT", model="TEXT")
        for name, kind in additions.items():
            if name not in columns:
                c.execute(f"ALTER TABLE tasks ADD COLUMN {name} {kind}")
        c.execute("""CREATE TABLE IF NOT EXISTS records (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
            url TEXT NOT NULL, version INTEGER NOT NULL, updated REAL NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS revisions (
            id TEXT, title TEXT, body TEXT, url TEXT, version INTEGER, updated REAL,
            PRIMARY KEY(id,version))""")
        c.execute("""CREATE TABLE IF NOT EXISTS requests (
            key TEXT PRIMARY KEY, digest TEXT, record_id TEXT, task_id TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS node (
            id INTEGER PRIMARY KEY, model TEXT, state TEXT, seen REAL)""")
        c.execute("CREATE INDEX IF NOT EXISTS queue ON tasks(status,available,created)")
        c.execute("CREATE INDEX IF NOT EXISTS history ON tasks(record_id,created)")


def expire(c, now):
    c.execute("""UPDATE tasks SET status=CASE WHEN attempts>=? THEN 'failed'
               ELSE 'queued' END, claim=NULL, lease=NULL WHERE status='running'
               AND (lease IS NULL OR lease<=?)""", (MAX_TRIES, now))


def forget(c, rid, version):
    """Erase only material at or before this revision, including derived answers."""
    c.execute("""UPDATE requests SET digest=NULL WHERE task_id IN
               (SELECT id FROM tasks WHERE record_id=? AND version<=?)""", (rid, version))
    c.execute("DELETE FROM tasks WHERE record_id=? AND version<=?", (rid, version))
    c.execute("DELETE FROM revisions WHERE id=? AND version<=?", (rid, version))
    c.execute("DELETE FROM records WHERE id=? AND version<=?", (rid, version))
    c.execute("UPDATE requests SET digest=NULL WHERE record_id=? AND task_id IS NULL", (rid,))


def erase(c, rid, version):
    # Flush tombstone before acknowledging erasure. No personal text in this file.
    with JOURNAL.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps([rid, version]) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    forget(c, rid, version)


def info(c):
    row = c.execute("SELECT model,state,seen FROM node WHERE id=1").fetchone()
    if not row or time.time() - row["seen"] > 45:
        return {"state": "offline"}
    return dict(row)
