"""Offline restore to a NEW path. Keep the latest deletion journal separate."""
import argparse
import os
import secrets
import json
import shutil
from pathlib import Path

from database import DB, JOURNAL, db, forget


def snapshot(source, dest):
    if not source.is_file():
        raise FileNotFoundError(source)
    dest.parent.mkdir(exist_ok=True, parents=True)
    dest.touch(mode=0o600, exist_ok=False)
    try:
        with db(path=source) as src, db(path=dest) as out:
            src.backup(out)
            if out.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("SQLite integrity check failed")
            out.execute("SELECT id FROM records LIMIT 1")
    except Exception:
        dest.unlink(missing_ok=True)
        raise


def backup(dest):
    with JOURNAL.open("a", encoding="utf-8"):
        pass
    snapshot(DB, dest)


def restore(source, journal, dest):
    if not journal.is_file():
        raise FileNotFoundError(journal)
    if dest.exists() or dest.with_suffix(".deletions").exists() or dest.suffix != ".db":
        raise ValueError("Select a fresh .db destination")
    tmp = dest.with_name(dest.name + ".partial")
    snapshot(source, tmp)
    try:
        with db(True, tmp) as c:
            for line in journal.read_text(encoding="utf-8").splitlines():
                rid, version = json.loads(line)
                forget(c, rid, version)
            c.execute("DELETE FROM node")
            c.execute("""UPDATE tasks SET status='queued',lease=NULL,claim=NULL,
                      available=0 WHERE status='running'""")
        with db(path=tmp) as c:
            c.execute("VACUUM")
        shutil.copyfile(journal, dest.with_suffix(".deletions"))
        tmp.rename(dest)
    finally:
        tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backup").add_argument("dest", type=Path)
    p = sub.add_parser("restore")
    for name in ("source", "journal", "dest"):
        p.add_argument(name, type=Path)
    sub.add_parser("init").add_argument("origin")
    args = parser.parse_args()
    if args.cmd == "backup":
        backup(args.dest)
    elif args.cmd == "restore":
        restore(args.source, args.journal, args.dest)
    else:
        if any(ch.isspace() for ch in args.origin):
            parser.error("Invalid origin")
        with os.fdopen(os.open(".env", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            print("PERSONALAI_ORIGIN=" + args.origin.rstrip("/"), file=f)
            for role in ("USER", "WORKER"):
                print(f"PERSONALAI_{role}_TOKEN=" + secrets.token_urlsafe(40), file=f)
