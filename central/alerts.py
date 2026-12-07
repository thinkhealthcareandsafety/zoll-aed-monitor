"""Alert engine. Two entry points:
  evaluate_report(): the newest report of a cabinet (AED status, readings out of range, expiry dates)
  evaluate_schedule(): once a minute: a cabinet that has missed its scheduled report, expiry dates passing
Alerts are de-duplicated (one active alert per cabinet and rule), escalate in place, and clear themselves when
the condition ends. A person can acknowledge (seen, still open) or resolve (closed) an alert."""
import datetime
import json
import time

from . import status as st
from .db import jloads, org_settings
from . import devconfig

SEV_RANK = {"info": 0, "warning": 1, "critical": 2}

# Default thresholds, seeded for every organisation (change them on the platform). Values follow docs/climate-sensor.md.
DEFAULT_RULES = [
    ("temp_max", ">", 45.0, "warning"), ("temp_max", ">", 50.0, "critical"),
    ("temp_min", "<", 5.0, "warning"), ("temp_min", "<", 0.0, "critical"),
    ("hum_max", ">", 90.0, "warning"), ("hum_max", ">", 95.0, "critical"),
    ("cpu_temp", ">", 80.0, "warning"),
    ("wifi", "<", -85.0, "warning"),
]
METRIC_LABEL = {"temp_max": "Cabinet temperature (highest)", "temp_min": "Cabinet temperature (lowest)",
                "hum_max": "Cabinet humidity", "cpu_temp": "Pi temperature", "wifi": "Wi-Fi signal"}
METRIC_UNIT = {"temp_max": "°C", "temp_min": "°C", "hum_max": "%", "cpu_temp": "°C", "wifi": "dBm"}


def seed_rules(db, org_id):
    for m, op, th, sev in DEFAULT_RULES:
        if not db.one("SELECT 1 FROM alert_rules WHERE org_id=? AND cabinet_id IS NULL AND metric=? AND op=? "
                      "AND severity=?", (org_id, m, op, sev)):
            db.run("INSERT INTO alert_rules(org_id,cabinet_id,metric,op,threshold,severity) VALUES(?,?,?,?,?,?)",
                   (org_id, None, m, op, th, sev))


# ---------- state changes ----------
def _queue(db, org_id, alert_id, kind, now):
    cfg = org_settings(db, org_id)["notify"]
    a = db.one("SELECT a.*, c.name AS cabinet, s.name AS site FROM alerts a JOIN cabinets c ON c.id=a.cabinet_id "
               "JOIN sites s ON s.id=c.site_id WHERE a.id=?", (alert_id,))
    if a is None or SEV_RANK[a["severity"]] < SEV_RANK.get(cfg["min_severity"], 1):
        return
    if kind == "resolved" and not cfg["send_recovery"]:
        return
    payload = json.dumps({"kind": kind, "alert_id": alert_id, "severity": a["severity"], "title": a["title"],
                          "detail": a["detail"], "cabinet": a["cabinet"], "site": a["site"], "rule": a["rule"],
                          "opened_at": a["opened_at"], "state": a["state"]})
    for ch in (["webhook"] if cfg["webhook_url"] else []) + (["email"] if cfg["emails"] else []):
        db.run("INSERT INTO notifications(org_id,alert_id,channel,kind,payload_json,next_try,created_at) "
               "VALUES(?,?,?,?,?,?,?)", (org_id, alert_id, ch, kind, payload, now, now))
    db.run("UPDATE alerts SET last_notified_at=?, notified_severity=? WHERE id=?", (now, a["severity"], alert_id))


def raise_alert(db, cab, rule, severity, title, detail, now):
    """Open an alert, or refresh the active one (and notify again only when it gets worse). Returns the event."""
    cur = db.one("SELECT * FROM alerts WHERE cabinet_id=? AND rule=? AND state!='resolved'", (cab["id"], rule))
    if cur:
        worse = SEV_RANK[severity] > SEV_RANK[cur["severity"]]
        db.run("UPDATE alerts SET severity=?, title=?, detail=?, last_seen_at=? WHERE id=?",
               (severity if worse or cur["state"] == "open" else cur["severity"], title, detail, now, cur["id"]))
        if worse:
            _queue(db, cab["org_id"], cur["id"], "escalated", now)
            return "escalated"
        return "updated"
    if (cab["maintenance_until"] or 0) > now:
        return "held"                              # cabinet in maintenance mode
    cur = db.run("INSERT INTO alerts(org_id,cabinet_id,rule,severity,title,detail,opened_at,last_seen_at) "
                 "VALUES(?,?,?,?,?,?,?,?)", (cab["org_id"], cab["id"], rule, severity, title, detail, now, now))
    _queue(db, cab["org_id"], cur.lastrowid, "opened", now)
    return "opened"


def clear_alert(db, cab, rule, now):
    cur = db.one("SELECT id FROM alerts WHERE cabinet_id=? AND rule=? AND state!='resolved'", (cab["id"], rule))
    if cur:
        db.run("UPDATE alerts SET state='resolved', resolved_at=?, resolved_how='auto', last_seen_at=? WHERE id=?",
               (now, now, cur["id"]))
        _queue(db, cab["org_id"], cur["id"], "resolved", now)
        return True
    return False


def acknowledge(db, org_id, alert_id, user_id, note="", now=None):
    now = now or time.time()
    r = db.run("UPDATE alerts SET state='acknowledged', acknowledged_by=?, acknowledged_at=?, ack_note=? "
               "WHERE id=? AND org_id=? AND state='open'", (user_id, now, note[:500], alert_id, org_id))
    return r.rowcount == 1


def resolve(db, org_id, alert_id, user_id, note="", now=None):
    now = now or time.time()
    r = db.run("UPDATE alerts SET state='resolved', resolved_by=?, resolved_at=?, resolved_how='manual', "
               "ack_note=CASE WHEN ?!='' THEN ? ELSE ack_note END WHERE id=? AND org_id=? AND state!='resolved'",
               (user_id, now, note[:500], note[:500], alert_id, org_id))
    return r.rowcount == 1


# ---------- rules ----------
def _rules_for(db, cab):
    """Cabinet rules replace organisation rules for the same metric+op+severity."""
    rows = db.q("SELECT * FROM alert_rules WHERE org_id=? AND enabled=1 AND (cabinet_id IS NULL OR cabinet_id=?)",
                (cab["org_id"], cab["id"]))
    out = {}
    for r in sorted(rows, key=lambda r: r["cabinet_id"] is not None):
        out[(r["metric"], r["op"], r["severity"])] = r
    return list(out.values())


def days_left(datestr, today):
    try:
        return (datetime.date.fromisoformat(datestr) - today).days
    except (ValueError, TypeError):
        return None


def _expiry(db, cab, now, report_expiry=None):
    today = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date()
    for key, label, field in (("pads", "Pads", "pads_expiry"), ("battery", "Battery", "battery_expiry")):
        date = cab[field] or (report_expiry or {}).get(key) or ""
        d = days_left(date, today) if date else None
        rule = "expiry_" + key
        if d is None or d > 30:
            clear_alert(db, cab, rule, now)
        elif d <= 0:
            raise_alert(db, cab, rule, "critical", "%s expired" % label, "%s expired on %s." % (label, date), now)
        else:
            raise_alert(db, cab, rule, "warning", "%s expire in %d days" % (label, d),
                        "%s expire on %s." % (label, date), now)


def evaluate_report(db, cab, rep, now):
    """rep: the validated report dict. Called only for the newest report of a cabinet."""
    s = rep.get("status") or ""
    level = st.level_of(s)
    if level in ("warning", "critical"):
        raise_alert(db, cab, "aed_status", level, st.TITLE.get(s, s), rep.get("detail") or "", now)
    else:
        clear_alert(db, cab, "aed_status", now)

    values = {}
    c = rep.get("climate") or {}
    sysd = rep.get("system") or {}
    if c.get("t_max") is not None:
        values["temp_max"] = c["t_max"]
    if c.get("t_min") is not None:
        values["temp_min"] = c["t_min"]
    if c.get("h_max") is not None:
        values["hum_max"] = c["h_max"]
    if sysd.get("cpu_temp") is not None:
        values["cpu_temp"] = sysd["cpu_temp"]
    if sysd.get("wifi") is not None:
        values["wifi"] = sysd["wifi"]
    rules = _rules_for(db, cab)
    for metric in values:
        for op in (">", "<"):
            rs = [r for r in rules if r["metric"] == metric and r["op"] == op]
            if not rs:
                continue
            hit = [r for r in rs if (values[metric] > r["threshold"] if op == ">" else values[metric] < r["threshold"])]
            key = "range:%s:%s" % (metric, op)
            if hit:
                worst = max(hit, key=lambda r: SEV_RANK[r["severity"]])
                raise_alert(db, cab, key, worst["severity"], "%s out of range" % METRIC_LABEL.get(metric, metric),
                            "%s is %.1f %s (limit %s %.1f)." % (METRIC_LABEL.get(metric, metric), values[metric],
                                                              METRIC_UNIT.get(metric, ""), op, worst["threshold"]), now)
            else:
                clear_alert(db, cab, key, now)
    _expiry(db, cab, now, rep.get("expiry"))


def report_interval(db, cab):
    """Minutes between scheduled reports for this cabinet (effective config)."""
    org = db.one("SELECT default_config_json FROM organisations WHERE id=?", (cab["org_id"],))
    site = db.one("SELECT config_json FROM sites WHERE id=?", (cab["site_id"],))
    cfg = devconfig.effective(jloads(org["default_config_json"]) if org else {},
                              jloads(site["config_json"]) if site else {}, jloads(cab["config_json"]))
    return cfg["report_minutes"]


def connection_state(last_report_at, interval_min, grace_min, now):
    """'pending' (never reported), 'online', 'late' (one report missed), 'offline' (two or more missed)."""
    if not last_report_at:
        return "pending"
    age = now - last_report_at
    if age <= (interval_min + grace_min) * 60:
        return "online"
    if age <= (2 * interval_min + grace_min) * 60:
        return "late"
    return "offline"


def evaluate_schedule(db, now=None):
    now = now or time.time()
    for cab in db.q("SELECT c.*, cs.last_report_at, cs.last_contact FROM cabinets c "
                    "LEFT JOIN cabinet_state cs ON cs.cabinet_id=c.id"):
        iv = report_interval(db, cab)
        grace = org_settings(db, cab["org_id"])["offline_grace_minutes"]
        cs = connection_state(cab["last_report_at"], iv, grace, now)
        if cs == "late":
            raise_alert(db, cab, "missed_report", "warning", "Scheduled report missed",
                        "No report for %d minutes (expected every %d)." % ((now - cab["last_report_at"]) // 60, iv), now)
        elif cs == "offline":
            raise_alert(db, cab, "missed_report", "critical", "Cabinet offline",
                        "No report for %d minutes (expected every %d)." % ((now - cab["last_report_at"]) // 60, iv), now)
        else:
            clear_alert(db, cab, "missed_report", now)
        if cs != "pending":
            _expiry(db, cab, now, None)
    remind(db, now)


def remind(db, now):
    """Repeat the notification for critical alerts nobody has acknowledged."""
    for a in db.q("SELECT * FROM alerts WHERE state='open' AND severity='critical'"):
        every = org_settings(db, a["org_id"])["notify"]["repeat_hours"] * 3600
        if every and (a["last_notified_at"] or 0) + every <= now:
            _queue(db, a["org_id"], a["id"], "reminder", now)
