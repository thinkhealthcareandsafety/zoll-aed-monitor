"""Report ingestion. A device key identifies exactly one cabinet; nothing in the payload can choose another."""
import datetime
import json
import re
import time

from . import alerts, devconfig, live, status as st
from .db import jloads, org_settings

MAX_REPORTS_PER_BATCH = 50
MAX_EVENTS_PER_REPORT = 200
MAX_AGE_DAYS = 400
FUTURE_TOLERANCE = 15 * 60
ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,64}$")
SNAP_RE = re.compile(r"^[A-Za-z0-9._-]{4,80}\.jpg$")


class BadReport(ValueError):
    pass


def _num(v, lo, hi, name, allow_none=True):
    if v is None:
        if allow_none:
            return None
        raise BadReport("%s is required" % name)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not lo <= v <= hi:
        raise BadReport("%s is not a valid number" % name)
    return float(v)


def _str(v, n):
    return "" if v is None else str(v)[:n]


def validate_report(r, now):
    if not isinstance(r, dict):
        raise BadReport("report must be an object")
    if not isinstance(r.get("report_id"), str) or not ID_RE.match(r["report_id"]):
        raise BadReport("report_id missing or malformed")
    pe = _num(r.get("period_end"), 1e9, now + FUTURE_TOLERANCE, "period_end", False)
    if pe < now - MAX_AGE_DAYS * 86400:
        raise BadReport("period_end is too old")
    ps = _num(r.get("period_start"), 1e9, pe, "period_start")
    out = {
        "report_id": r["report_id"], "period_end": pe, "period_start": ps,
        "sent_at": _num(r.get("sent_at"), 1e9, 4e9, "sent_at"),
        "buffered": bool(r.get("buffered")), "urgent": bool(r.get("urgent")),
        "status": _str(r.get("status"), 32), "detail": _str(r.get("detail"), 300),
        "fw_version": _str(r.get("fw_version"), 32), "hw_info": _str(r.get("hw_info"), 120),
        "config_version": int(_num(r.get("config_version"), 0, 1e9, "config_version") or 0),
        "ready_share": _num(r.get("ready_share"), 0, 1, "ready_share"),
        "door": r.get("door") if r.get("door") in ("open", "closed") else None,
    }
    c = r.get("climate") or {}
    out["climate"] = {k: _num(c.get(k), -60, 150, "climate." + k) for k in ("t_avg", "t_min", "t_max")}
    out["climate"].update({k: _num(c.get(k), 0, 100, "climate." + k) for k in ("h_avg", "h_max")})
    s = r.get("system") or {}
    out["system"] = {"cpu_temp": _num(s.get("cpu_temp"), -40, 150, "cpu_temp"), "cpu": _num(s.get("cpu"), 0, 100, "cpu"),
                     "mem": _num(s.get("mem"), 0, 100, "mem"), "wifi": _num(s.get("wifi"), -130, 0, "wifi")}
    a = r.get("audio") or {}
    out["audio"] = {"beeps": int(_num(a.get("beeps"), 0, 1e6, "beeps") or 0), "rms": _num(a.get("rms"), 0, 1e6, "rms"),
                    "listening": bool(a.get("listening", True))}
    e = r.get("expiry") or {}
    out["expiry"] = {"pads": _str(e.get("pads"), 10), "battery": _str(e.get("battery"), 10)}
    evs = r.get("events") or []
    if not isinstance(evs, list) or len(evs) > MAX_EVENTS_PER_REPORT:
        raise BadReport("events: at most %d per report" % MAX_EVENTS_PER_REPORT)
    out["events"] = []
    for ev in evs:
        if not isinstance(ev, dict):
            raise BadReport("event must be an object")
        out["events"].append({"id": int(_num(ev.get("id"), 0, 2 ** 62, "event id", False)),
                              "ts": _num(ev.get("ts"), 1e9, now + FUTURE_TOLERANCE, "event ts", False),
                              "level": ev.get("level") if ev.get("level") in ("info", "warning", "critical", "ok") else "info",
                              "code": _str(ev.get("code"), 32), "message": _str(ev.get("message"), 300),
                              "snapshot": ev["snapshot"] if isinstance(ev.get("snapshot"), str) and SNAP_RE.match(ev["snapshot"]) else ""})
    cr = r.get("command_results") or []
    out["command_results"] = [{"id": int(c["id"]), "ok": bool(c.get("ok")), "result": _str(c.get("result"), 300)}
                              for c in cr if isinstance(c, dict) and isinstance(c.get("id"), int)][:50]
    return out


def effective_config(db, cab):
    org = db.one("SELECT default_config_json FROM organisations WHERE id=?", (cab["org_id"],))
    site = db.one("SELECT config_json FROM sites WHERE id=?", (cab["site_id"],))
    return devconfig.effective(jloads(org["default_config_json"]) if org else {},
                               jloads(site["config_json"]) if site else {}, jloads(cab["config_json"]))


def pending_commands(db, cab_id, now):
    db.run("UPDATE commands SET state='expired', finished_at=? WHERE cabinet_id=? AND state IN('pending','delivered') "
           "AND expires_at<?", (now, cab_id, now))
    rows = db.q("SELECT id,type,args_json FROM commands WHERE cabinet_id=? AND state IN('pending','delivered') "
                "ORDER BY id LIMIT 10", (cab_id,))
    ids = [r["id"] for r in rows]
    for i in ids:
        db.run("UPDATE commands SET state='delivered', delivered_at=COALESCE(delivered_at,?) WHERE id=?", (now, i))
    return [{"id": r["id"], "type": r["type"], "args": jloads(r["args_json"])} for r in rows]


def device_response(db, cab, config_version_seen, now):
    resp = {"ok": True, "server_time": now, "commands": pending_commands(db, cab["id"], now)}
    cfg = effective_config(db, cab)
    resp["config_version"] = cab["config_version"]
    if config_version_seen != cab["config_version"]:
        resp["config"] = cfg
    resp["next_report_seconds"] = cfg["report_minutes"] * 60
    resp["live"] = live.lease_info(db, cab["id"], now)
    resp["camera"] = live.camera_info_for_device(db, cab["id"], now)          # tells the Pi to push sensor snapshots while someone watches
    resp["poll_seconds"] = cfg["live_poll_seconds"]
    return resp


def touch_contact(db, device, cab, config_seen, ip, sent_at, now):
    db.run("UPDATE devices SET last_ip=?, clock_skew=? WHERE id=?",
           (ip[:64], (sent_at - now) if sent_at else 0, device["id"]))
    db.run("INSERT INTO cabinet_state(cabinet_id,org_id,last_contact,config_version_seen) VALUES(?,?,?,?) "
           "ON CONFLICT(cabinet_id) DO UPDATE SET last_contact=excluded.last_contact, "
           "config_version_seen=COALESCE(excluded.config_version_seen, config_version_seen)",
           (cab["id"], cab["org_id"], now, config_seen))


def ingest_one(db, device, cab, rep, ip, now):
    """Store one validated report. Returns 'stored' or 'duplicate'. Idempotent on (cabinet, report_id)."""
    with db.tx() as c:
        try:
            cur = c.execute("INSERT INTO reports(org_id,cabinet_id,report_id,received_at,period_start,period_end,"
                            "sent_at,buffered,urgent) VALUES(?,?,?,?,?,?,?,?,?)",
                            (cab["org_id"], cab["id"], rep["report_id"], now, rep["period_start"], rep["period_end"],
                             rep["sent_at"], int(rep["buffered"]), int(rep["urgent"])))
        except Exception as e:
            if "UNIQUE" in str(e):
                return "duplicate"
            raise
        pk = cur.lastrowid
        cl, sy, au = rep["climate"], rep["system"], rep["audio"]
        c.execute("INSERT INTO readings(org_id,cabinet_id,report_pk,ts,status,ready_share,temp_avg,temp_min,temp_max,"
                  "hum_avg,hum_max,cpu_temp,cpu,mem,wifi,beeps,door,audio_rms) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (cab["org_id"], cab["id"], pk, rep["period_end"], rep["status"], rep["ready_share"], cl["t_avg"],
                   cl["t_min"], cl["t_max"], cl["h_avg"], cl["h_max"], sy["cpu_temp"], sy["cpu"], sy["mem"], sy["wifi"],
                   au["beeps"], rep["door"], au["rms"]))
        for ev in rep["events"]:
            c.execute("INSERT OR IGNORE INTO events(org_id,cabinet_id,ts,level,code,message,device_event_id,snapshot) "
                      "VALUES(?,?,?,?,?,?,?,?)", (cab["org_id"], cab["id"], ev["ts"], ev["level"], ev["code"],
                                                  ev["message"], ev["id"], ev["snapshot"]))
        for r in rep["command_results"]:
            c.execute("UPDATE commands SET state=?, finished_at=?, result=? WHERE id=? AND cabinet_id=? "
                      "AND state IN('pending','delivered')",
                      ("done" if r["ok"] else "failed", now, r["result"], r["id"], cab["id"]))
        # the cabinet's "current" picture only moves forward in time: a buffered old report never overwrites a newer one
        st_row = c.execute("SELECT last_period_end FROM cabinet_state WHERE cabinet_id=?", (cab["id"],)).fetchone()
        newest = st_row is None or st_row["last_period_end"] is None or rep["period_end"] >= st_row["last_period_end"]
        today = datetime.datetime.fromtimestamp(now, datetime.timezone.utc).date()
        pads = alerts.days_left(cab["pads_expiry"] or rep["expiry"]["pads"], today)
        batt = alerts.days_left(cab["battery_expiry"] or rep["expiry"]["battery"], today)
        c.execute("INSERT INTO cabinet_state(cabinet_id,org_id,last_contact,last_report_at,last_period_end,status,"
                  "status_level,detail,door,temp,humidity,ready_share,cpu_temp,wifi,pads_days,battery_days,"
                  "config_version_seen,fw_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                  "ON CONFLICT(cabinet_id) DO UPDATE SET last_contact=?, last_report_at=MAX(COALESCE(last_report_at,0),?),"
                  "config_version_seen=?, fw_version=?",
                  (cab["id"], cab["org_id"], now, now, rep["period_end"], rep["status"], st.level_of(rep["status"]),
                   rep["detail"], rep["door"], cl["t_avg"], cl["h_avg"], rep["ready_share"], sy["cpu_temp"], sy["wifi"],
                   pads, batt, rep["config_version"], rep["fw_version"], now, now, rep["config_version"],
                   rep["fw_version"]))
        if newest:
            c.execute("UPDATE cabinet_state SET last_period_end=?, status=?, status_level=?, detail=?, door=?, temp=?, "
                      "humidity=?, ready_share=?, cpu_temp=?, wifi=?, pads_days=?, battery_days=? WHERE cabinet_id=?",
                      (rep["period_end"], rep["status"], st.level_of(rep["status"]), rep["detail"], rep["door"],
                       cl["t_avg"], cl["h_avg"], rep["ready_share"], sy["cpu_temp"], sy["wifi"], pads, batt, cab["id"]))
            c.execute("UPDATE cabinet_state SET audio_listening=? WHERE cabinet_id=?", (int(au["listening"]), cab["id"]))
        c.execute("UPDATE devices SET fw_version=?, hw_info=CASE WHEN ?!='' THEN ? ELSE hw_info END WHERE id=?",
                  (rep["fw_version"], rep["hw_info"], rep["hw_info"], device["id"]))
    alerts.clear_alert(db, cab, "missed_report", now)       # it reported: no longer missing
    if newest:
        alerts.evaluate_report(db, cab, rep, now)
    return "stored"


def ingest_batch(db, device, cab, body, ip, now=None):
    """body: {'reports': [...]} (a buffered backlog, oldest first) or a single report. Returns the response dict."""
    now = now or time.time()
    reps = body.get("reports") if isinstance(body, dict) and "reports" in body else [body]
    if not isinstance(reps, list) or not reps or len(reps) > MAX_REPORTS_PER_BATCH:
        raise BadReport("send 1 to %d reports" % MAX_REPORTS_PER_BATCH)
    results, seen = [], None
    ok = []
    for raw in reps:
        try:
            rep = validate_report(raw, now)
        except (BadReport, TypeError, ValueError) as e:
            results.append({"report_id": raw.get("report_id") if isinstance(raw, dict) else None, "status": "rejected",
                            "error": str(e)})
            continue
        ok.append(rep)
    for rep in sorted(ok, key=lambda r: r["period_end"]):      # oldest first, so "current" ends on the newest
        rep["buffered"] = rep["buffered"] or (now - rep["period_end"] > 15 * 60 and not rep["urgent"])
        results.append({"report_id": rep["report_id"], "status": ingest_one(db, device, cab, rep, ip, now)})
        seen = rep["config_version"]
    touch_contact(db, device, cab, seen, ip, max([r["sent_at"] or 0 for r in ok] or [0]), now)
    cab = db.one("SELECT * FROM cabinets WHERE id=?", (cab["id"],))
    resp = device_response(db, cab, seen, now)
    resp["results"] = results
    return resp
