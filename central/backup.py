"""Database backups: a consistent copy of the SQLite file, made while the server keeps running.

Uses SQLite's online backup API, so the copy is never half-written even while devices report.
Copies go to <data_dir>/backups/central-YYYYMMDD-HHMMSS.db; the newest KEEP are kept.
Pictures, clips and site images are plain files under <data_dir> and are not inside the database:
copy the whole data folder for a complete off-machine backup (see docs/central-server.md).
"""
import glob
import logging
import os
import re
import sqlite3
import time

log = logging.getLogger("central")
KEEP = 14
NAME_RE = re.compile(r"^central-\d{8}-\d{6}\.db$")


def folder(data_dir):
    return os.path.join(data_dir, "backups")


def make(db, data_dir, now=None, keep=KEEP):
    """Write one backup and prune old ones. Returns the new file's path."""
    now = now or time.time()
    os.makedirs(folder(data_dir), exist_ok=True)
    path = os.path.join(folder(data_dir), "central-%s.db" % time.strftime("%Y%m%d-%H%M%S", time.localtime(now)))
    tmp = path + ".part"
    dst = sqlite3.connect(tmp)
    try:
        db.conn.backup(dst)
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        dst.close()
    if ok != "ok":
        os.remove(tmp)
        raise RuntimeError("backup failed its integrity check: %s" % ok)
    os.replace(tmp, path)
    for old in listing(data_dir)[keep:]:
        try:
            os.remove(os.path.join(folder(data_dir), old["name"]))
        except OSError:
            pass
    db.run("INSERT INTO meta(key,value) VALUES('last_backup',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(now),))
    log.info("database backup written: %s", path)
    return path


def listing(data_dir):
    """Backups, newest first: [{name, size, ts}]."""
    out = []
    for p in glob.glob(os.path.join(folder(data_dir), "central-*.db")):
        n = os.path.basename(p)
        if NAME_RE.match(n):
            out.append({"name": n, "size": os.path.getsize(p), "ts": os.path.getmtime(p)})
    return sorted(out, key=lambda x: x["name"], reverse=True)


def last(db):
    r = db.one("SELECT value FROM meta WHERE key='last_backup'")
    return float(r["value"]) if r else None


def due(db, now, every=86400):
    t = last(db)
    return t is None or now - t >= every
