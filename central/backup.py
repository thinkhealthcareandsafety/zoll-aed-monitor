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


RESTORE_NAME = "restore.tgz"


def restore_pending(data_dir, now=None):
    """If <data_dir>/restore.tgz exists (made by deploy/windows/export-data.cmd), put its contents in place
    of the current data before the database is opened. The old data goes to <data_dir>/before-restore-<time>/,
    the archive is renamed restored-<time>.tgz. Used on hosts without a shell, e.g. Render: upload the file, restart.
    Returns the folder the old data was moved to, or None when there was nothing to restore."""
    import shutil
    import tarfile
    src = os.path.join(data_dir, RESTORE_NAME)
    if not os.path.isfile(src):
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now or time.time()))
    stage = os.path.join(data_dir, ".restore-" + stamp)
    try:
        with tarfile.open(src, "r:gz") as t:
            members = []
            for m in t.getmembers():
                name = os.path.normpath(m.name)
                if name.startswith(("..", "/")) or os.path.isabs(name) or not (m.isfile() or m.isdir()):
                    raise ValueError("unsafe entry in the archive: %s" % m.name)
                members.append(m)
            if hasattr(tarfile, "data_filter"):
                t.extractall(stage, members=members, filter="data")
            else:
                t.extractall(stage, members=members)
        db = os.path.join(stage, "central.db")
        if not os.path.isfile(db):
            raise ValueError("the archive has no central.db")
        c = sqlite3.connect(db)
        try:
            ok = c.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            c.close()
        if ok != "ok":
            raise ValueError("central.db in the archive is damaged")
    except Exception as e:
        shutil.rmtree(stage, ignore_errors=True)
        bad = os.path.join(data_dir, "restore-failed-%s.tgz" % stamp)
        os.replace(src, bad)
        log.error("restore not done (%s); the file was renamed %s and the current data kept", e, os.path.basename(bad))
        return None
    old = os.path.join(data_dir, "before-restore-" + stamp)
    os.makedirs(old)
    keep = {RESTORE_NAME, os.path.basename(stage), os.path.basename(old), "lost+found"}
    for name in os.listdir(data_dir):
        if name not in keep and not name.startswith(("before-restore-", "restored-", "restore-failed-")):
            shutil.move(os.path.join(data_dir, name), os.path.join(old, name))
    for name in os.listdir(stage):
        shutil.move(os.path.join(stage, name), os.path.join(data_dir, name))
    os.rmdir(stage)
    os.replace(src, os.path.join(data_dir, "restored-%s.tgz" % stamp))
    log.info("restored the data from %s; the previous data is in %s", RESTORE_NAME, old)
    return old
