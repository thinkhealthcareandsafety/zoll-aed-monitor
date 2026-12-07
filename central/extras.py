"""Phase 2 additions kept apart from api.py: maintenance log, false-alarm flag, central call list, CSV reports, platform health.
register(app) adds the routes. Everything is scoped to the caller's organisation."""
import csv
import io
import os
import shutil

import callmgr
from .db import audit
from . import backup
from .api import HttpError, need

KINDS = ("visit", "task", "note", "pads_replaced", "battery_replaced", "self_test")


def register(app):
    r = app.route
    r("GET", r"/api/cabinets/(\d+)/maintenance", lambda ctx, d: maintenance_list(app, ctx))
    r("POST", r"/api/cabinets/(\d+)/maintenance", lambda ctx, d: maintenance_add(app, ctx, d), "operator")
    r("POST", r"/api/maintenance/(\d+)/done", lambda ctx, d: maintenance_done(app, ctx), "operator")
    r("GET", "/api/maintenance/open", lambda ctx, d: maintenance_open(app, ctx))
    r("POST", r"/api/alerts/(\d+)/false-alarm", lambda ctx, d: false_alarm(app, ctx, d), "operator")
    r("GET", "/api/alerts/false-alarm-rate", lambda ctx, d: false_alarm_rate(app, ctx))
    r("GET", "/api/call-contacts", lambda ctx, d: contacts_get(app, ctx))
    r("PUT", "/api/call-contacts", lambda ctx, d: contacts_put(app, ctx, d), "admin")
    r("GET", "/api/reports/readings.csv", lambda ctx, d: readings_csv(app, ctx))
    r("GET", "/api/platform/health", lambda ctx, d: platform_health(app, ctx), "admin")
    r("POST", "/api/platform/backup", lambda ctx, d: backup_now(app, ctx), "admin")


# ---- maintenance log ----
def maintenance_list(app, ctx):
    c = app.cab(ctx, ctx["args"][0])
    rows = app.db.q("SELECT m.*, u.email AS by FROM maintenance_log m LEFT JOIN users u ON u.id=m.user_id "
                    "WHERE m.cabinet_id=? ORDER BY m.ts DESC LIMIT 200", (c["id"],))
    return {"entries": [{k: x[k] for k in ("id", "ts", "kind", "note", "due_date", "done", "by")} for x in rows]}


def maintenance_add(app, ctx, d):
    c = app.cab(ctx, ctx["args"][0])
    need(d.get("kind") in KINDS, "kind must be one of: " + ", ".join(KINDS))
    note, due = str(d.get("note", "")).strip()[:1000], str(d.get("due_date", ""))
    need(not due or (len(due) == 10 and due[4] == "-" and due[7] == "-"), "due_date must be YYYY-MM-DD or empty.")
    need(d["kind"] != "task" or due, "A task needs a due date.")
    cur = app.db.run("INSERT INTO maintenance_log(org_id,cabinet_id,ts,kind,note,due_date,user_id) VALUES(?,?,?,?,?,?,?)",
                     (c["org_id"], c["id"], ctx["now"], d["kind"], note, due, ctx["user"]["id"]))
    app.log(ctx, "maintenance.add", "cabinet", c["id"], after={"kind": d["kind"], "due_date": due})
    return {"id": cur.lastrowid}


def maintenance_done(app, ctx):
    n = app.db.run("UPDATE maintenance_log SET done=1 WHERE id=? AND org_id=? AND kind='task'",
                   (int(ctx["args"][0]), ctx["user"]["org_id"])).rowcount
    need(n == 1, "Task not found.", 404)
    return {"ok": True}


def maintenance_open(app, ctx):
    """Open tasks, overdue first (the 'due soon' list)."""
    rows = app.db.q("SELECT m.id,m.cabinet_id,c.name AS cabinet,s.name AS site,m.note,m.due_date FROM maintenance_log m "
                    "JOIN cabinets c ON c.id=m.cabinet_id JOIN sites s ON s.id=c.site_id "
                    "WHERE m.org_id=? AND m.kind='task' AND m.done=0 ORDER BY m.due_date LIMIT 200", (ctx["user"]["org_id"],))
    return {"tasks": [dict(x) for x in rows]}


# ---- false alarms ----
def false_alarm(app, ctx, d):
    n = app.db.run("UPDATE alerts SET false_alarm=? WHERE id=? AND org_id=?",
                   (1 if d.get("value", True) else 0, int(ctx["args"][0]), ctx["user"]["org_id"])).rowcount
    need(n == 1, "Alert not found.", 404)
    app.log(ctx, "alert.false_alarm", "alert", int(ctx["args"][0]), after={"value": bool(d.get("value", True))})
    return {"ok": True}


def false_alarm_rate(app, ctx):
    """Per cabinet over the last 7 days: alerts opened, how many were flagged false."""
    since = ctx["now"] - 7 * 86400
    rows = app.db.q("SELECT c.id, c.name, COUNT(*) AS alerts, SUM(a.false_alarm) AS false_alarms FROM alerts a "
                    "JOIN cabinets c ON c.id=a.cabinet_id WHERE a.org_id=? AND a.opened_at>=? GROUP BY c.id ORDER BY c.name",
                    (ctx["user"]["org_id"], since))
    return {"days": 7, "cabinets": [{"id": x["id"], "name": x["name"], "alerts": x["alerts"], "false_alarms": x["false_alarms"] or 0,
                                     "rate": round((x["false_alarms"] or 0) / x["alerts"], 2)} for x in rows]}


# ---- central call list (stored and validated here; the Pi does not use it until a later step pushes it to the box) ----
def contacts_get(app, ctx):
    q, a = "SELECT id,site_id,name,target,position FROM call_contacts WHERE org_id=?", [ctx["user"]["org_id"]]
    if ctx["query"].get("site_id"):
        q += " AND site_id=?"
        a.append(int(ctx["query"]["site_id"]))
    return {"contacts": [dict(x) for x in app.db.q(q + " ORDER BY site_id, position", a)]}


def contacts_put(app, ctx, d):
    org = ctx["user"]["org_id"]
    sid = d.get("site_id")
    need(sid is None or app.db.one("SELECT 1 FROM sites WHERE id=? AND org_id=?", (sid, org)), "Unknown site.")
    entries = d.get("contacts")
    need(isinstance(entries, list) and len(entries) <= 10, "contacts must be a list of at most 10.")
    good, problems = callmgr.clean_list(entries, d.get("extra_blocked") or ())
    need(not problems, "Not saved. " + "; ".join(problems))          # refuses emergency and short numbers, never dials
    with app.db.tx() as c:
        c.execute("DELETE FROM call_contacts WHERE org_id=? AND site_id IS ?", (org, sid))
        for i, e in enumerate(good):
            c.execute("INSERT INTO call_contacts(org_id,site_id,name,target,position) VALUES(?,?,?,?,?)", (org, sid, e["name"], e["target"], i))
    app.log(ctx, "call_contacts.update", "site", sid, after={"count": len(good)})
    return {"ok": True, "saved": len(good)}


# ---- CSV ----
def _safe(v):
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") and not _is_num(s) else s


def _is_num(s):
    try:
        float(s)
        return True
    except ValueError:
        return False


def readings_csv(app, ctx):
    q = ctx["query"]
    org = ctx["user"]["org_id"]
    try:
        hours = min(max(float(q.get("hours", 168)), 1), 24 * 366)
    except ValueError:
        raise HttpError(400, "hours must be a number.")
    where, a = "r.org_id=? AND r.ts>=?", [org, ctx["now"] - hours * 3600]
    if q.get("cabinet_id"):
        app.cab(ctx, q["cabinet_id"])
        where += " AND r.cabinet_id=?"
        a.append(int(q["cabinet_id"]))
    elif q.get("site_id"):
        need(app.db.one("SELECT 1 FROM sites WHERE id=? AND org_id=?", (int(q["site_id"]), org)), "Site not found.", 404)
        where += " AND c.site_id=?"
        a.append(int(q["site_id"]))
    rows = app.db.q("SELECT s.name site, c.name cabinet, r.ts, r.status, r.ready_share, r.temp_avg, r.temp_min, r.temp_max, r.hum_avg, "
                    "r.hum_max, r.cpu_temp, r.wifi, r.beeps, r.door FROM readings r JOIN cabinets c ON c.id=r.cabinet_id "
                    "JOIN sites s ON s.id=c.site_id WHERE " + where + " ORDER BY s.name, c.name, r.ts LIMIT 100000", a)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["site", "cabinet", "time_utc", "status", "ready_share", "temp_avg", "temp_min", "temp_max", "hum_avg", "hum_max",
                "pi_temp", "wifi_dbm", "beeps", "door"])
    import datetime
    for x in rows:
        w.writerow([_safe(x["site"]), _safe(x["cabinet"]),
                    datetime.datetime.fromtimestamp(x["ts"], datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")] +
                   [_safe(x[k]) for k in ("status", "ready_share", "temp_avg", "temp_min", "temp_max", "hum_avg", "hum_max",
                                          "cpu_temp", "wifi", "beeps", "door")])
    return 200, {"Content-Type": "text/csv; charset=utf-8", "Content-Disposition": 'attachment; filename="readings.csv"',
                 "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}, out.getvalue().encode()


# ---- platform health ----
def _dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def platform_health(app, ctx):
    db, now = app.db, ctx["now"]
    org = ctx["user"]["org_id"]
    tick = db.one("SELECT value FROM meta WHERE key='last_tick'")
    last = float(tick["value"]) if tick else None
    du = shutil.disk_usage(app.data_dir)
    n = lambda sql, *a: db.one(sql, a)["n"]
    return {"now": now, "schema_version": int(db.one("SELECT value FROM meta WHERE key='schema_version'")["value"]),
            "scheduler_last_tick": last, "scheduler_ok": last is not None and now - last < 180,
            "disk": {"free": du.free, "total": du.total},
            "storage": {"snapshots": _dir_size(os.path.join(app.data_dir, "snapshots")), "clips": _dir_size(os.path.join(app.data_dir, "clips"))},
            "cabinets": n("SELECT COUNT(*) n FROM cabinets WHERE org_id=?", org),
            "devices": n("SELECT COUNT(*) n FROM devices WHERE org_id=? AND revoked_at IS NULL", org),
            "notifications": {"pending": n("SELECT COUNT(*) n FROM notifications WHERE org_id=? AND state='pending'", org),
                              "failed": n("SELECT COUNT(*) n FROM notifications WHERE org_id=? AND state='failed'", org)},
            "pending_commands": n("SELECT COUNT(*) n FROM commands WHERE org_id=? AND state IN('pending','delivered')", org),
            "backups": {"last": backup.last(db), "every_hours": app.cfg.get("backup_hours", 24),
                        "folder": backup.folder(app.data_dir), "files": backup.listing(app.data_dir)[:20]}}


def backup_now(app, ctx):
    t = backup.last(app.db)
    if t and ctx["now"] - t < 300:
        raise HttpError(429, "A backup was made less than 5 minutes ago.")
    path = backup.make(app.db, app.data_dir, ctx["now"], app.cfg.get("backup_keep", backup.KEEP))
    app.log(ctx, "platform.backup", "org", ctx["user"]["org_id"])
    return {"ok": True, "name": os.path.basename(path)}
