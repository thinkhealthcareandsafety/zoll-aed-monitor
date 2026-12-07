"""Data retention: delete old rows and clip files per the organisation's settings (0 = keep)."""
import logging
import os
import time

from .db import org_settings

log = logging.getLogger("central.retention")


def purge(db, now=None):
    now = now or time.time()
    counts = {}
    for org in db.q("SELECT id FROM organisations"):
        days = org_settings(db, org["id"])["retention_days"]
        oid = org["id"]

        def cut(key):
            return now - days[key] * 86400 if days.get(key) else None

        c = cut("readings")
        if c:
            counts["readings"] = db.run("DELETE FROM readings WHERE org_id=? AND ts<?", (oid, c)).rowcount
            db.run("DELETE FROM reports WHERE org_id=? AND period_end<?", (oid, c))
        c = cut("events")
        if c:
            counts["events"] = db.run("DELETE FROM events WHERE org_id=? AND ts<?", (oid, c)).rowcount
        c = cut("clips")
        if c:
            old = db.q("SELECT id,path FROM clips WHERE org_id=? AND started_at<?", (oid, c))
            for r in old:
                try:
                    os.remove(r["path"])
                except OSError:
                    pass
                db.run("DELETE FROM clips WHERE id=?", (r["id"],))
            counts["clips"] = len(old)
        c = cut("snapshots")
        if c:
            old = db.q("SELECT id,path FROM snapshots WHERE org_id=? AND ts<?", (oid, c))
            for r in old:
                try:
                    os.remove(r["path"])
                except OSError:
                    pass
                db.run("DELETE FROM snapshots WHERE id=?", (r["id"],))
            counts["snapshots"] = len(old)
        c = cut("resolved_alerts")
        if c:
            counts["alerts"] = db.run("DELETE FROM alerts WHERE org_id=? AND state='resolved' AND resolved_at<?",
                                      (oid, c)).rowcount
        c = cut("commands")
        if c:
            counts["commands"] = db.run("DELETE FROM commands WHERE org_id=? AND state!='pending' AND created_at<?",
                                        (oid, c)).rowcount
        c = cut("audit")
        if c:
            counts["audit"] = db.run("DELETE FROM audit_log WHERE org_id=? AND ts<?", (oid, c)).rowcount
    db.run("DELETE FROM notifications WHERE state!='pending' AND created_at<?", (now - 30 * 86400,))
    db.run("DELETE FROM enrollment_tokens WHERE expires_at<?", (now - 7 * 86400,))
    return counts
