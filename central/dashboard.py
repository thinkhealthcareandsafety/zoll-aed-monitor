"""Aggregates for the dashboard and the site pages. Read-only, always scoped to one organisation."""
import json

from . import live as livemod, status as st
from .db import jloads

SEV_NUM = {"critical": 2, "warning": 1, "info": 0}


def _rows(api, ctx, site_id=None):
    """Fleet rows (the same shape as /api/fleet), optionally for one site."""
    cabs = api.fleet(ctx, None)["cabinets"]
    return [c for c in cabs if site_id is None or c["site_id"] == site_id]


def trends(db, org, cab_ids, now, hours=48):
    """Hourly fleet series over the cabinets in cab_ids: one list of rows per measure (ts + value)."""
    if not cab_ids:
        return {"hours": hours, "ready": [], "temp": [], "hum": [], "beeps": [], "reporting": []}
    since = now - hours * 3600
    ph = ",".join("?" * len(cab_ids))
    rows = db.q("SELECT CAST(ts/3600 AS INT)*3600 AS ts, AVG(ready_share) ready, AVG(temp_avg) temp, MIN(temp_min) tmin, "
                "MAX(temp_max) tmax, AVG(hum_avg) hum, MAX(hum_max) hmax, SUM(beeps) beeps, COUNT(DISTINCT cabinet_id) n "
                "FROM readings WHERE org_id=? AND cabinet_id IN (%s) AND ts>=? GROUP BY 1 ORDER BY 1" % ph,
                [org] + list(cab_ids) + [since])
    f = lambda k, m=1: [{"ts": r["ts"], k: None if r[k] is None else r[k] * m} for r in rows]
    return {"hours": hours,
            "ready": [{"ts": r["ts"], "v": None if r["ready"] is None else r["ready"] * 100} for r in rows],
            "temp": [{"ts": r["ts"], "v": r["temp"], "lo": r["tmin"], "hi": r["tmax"]} for r in rows],
            "hum": [{"ts": r["ts"], "v": r["hum"], "hi": r["hmax"]} for r in rows],
            "beeps": [{"ts": r["ts"], "v": r["beeps"]} for r in rows],
            "reporting": [{"ts": r["ts"], "v": r["n"]} for r in rows]}


def sensor_health(db, org, cabs, now):
    """Per sensor kind, how many cabinets are ok / warning / critical / unknown. Cabinets that are offline or have
    never reported count as unknown for every sensor (we cannot know)."""
    kinds = ["camera", "audio", "door", "climate", "call", "pi"]
    out = {k: {"ok": 0, "warning": 0, "critical": 0, "unknown": 0} for k in kinds}
    if not cabs:
        return out
    ids = [c["id"] for c in cabs]
    ph = ",".join("?" * len(ids))
    st_rows = {r["cabinet_id"]: r for r in db.q("SELECT * FROM cabinet_state WHERE cabinet_id IN (%s)" % ph, ids)}
    open_rules = {}
    for a in db.q("SELECT cabinet_id, rule, severity FROM alerts WHERE state!='resolved' AND cabinet_id IN (%s)" % ph, ids):
        open_rules.setdefault(a["cabinet_id"], {})[a["rule"]] = a["severity"]
    live_ids = {r["cabinet_id"]: r["data_json"] for r in db.q(
        "SELECT cabinet_id,data_json FROM live_state WHERE cabinet_id IN (%s) AND ts>=?" % ph, ids + [now - 600])}
    for c in cabs:
        if c["connection"] in ("offline", "pending"):
            for k in kinds:
                out[k]["unknown"] += 1
            continue
        s = st_rows.get(c["id"])
        ra = open_rules.get(c["id"], {})
        lv = livemod.from_report(dict(s)) if s else {}
        if c["id"] in live_ids:                        # fresher data, when someone has watched recently
            lv = jloads(live_ids[c["id"]])
        sev = lambda *rules: max([ra[r] for r in rules if r in ra], key=lambda x: SEV_NUM[x], default="ok")
        level = {}
        level["camera"] = st.level_of(c["status"]) if c["status"] else "unknown"
        au = (lv.get("audio") or {}).get("enabled")
        level["audio"] = "unknown" if au is None else ("ok" if au else "warning")
        dstate = (lv.get("door") or {}).get("state")
        level["door"] = "unknown" if dstate is None else ("ok" if dstate == "closed" else "warning")
        if "range:temp_max:>" in ra or "range:temp_min:<" in ra or "range:hum_max:>" in ra:
            level["climate"] = sev("range:temp_max:>", "range:temp_min:<", "range:hum_max:>")
        else:
            level["climate"] = "ok" if c["temp"] is not None else "unknown"
        ca = lv.get("call") or {}
        level["call"] = "unknown" if not ca.get("enabled") else ("ok" if ca.get("state") in ("", "idle") else "warning")
        pi = sev("range:cpu_temp:>", "range:wifi:<")
        level["pi"] = pi if (pi != "ok" or (s and (s["cpu_temp"] is not None or s["wifi"] is not None))) else "unknown"
        for k in kinds:
            lvl = level[k] if level[k] in out[k] else ("ok" if level[k] == "info" else "unknown")
            out[k][lvl] += 1
    return out


def expiry_due(cabs, within=60):
    rows = []
    for c in cabs:
        for label, d in (("Pads", c["pads_days"]), ("Battery", c["battery_days"])):
            if d is not None and d <= within:
                rows.append({"cabinet_id": c["id"], "cabinet": c["name"], "site_id": c["site_id"], "site": c["site"],
                             "item": label, "days": d})
    return sorted(rows, key=lambda r: r["days"])


def recent_events(db, org, cab_ids, limit=15):
    if not cab_ids:
        return []
    ph = ",".join("?" * len(cab_ids))
    rows = db.q("SELECT e.ts,e.level,e.code,e.message,e.cabinet_id,c.name cabinet,s.name site,c.site_id,e.snapshot "
                "FROM events e JOIN cabinets c ON c.id=e.cabinet_id JOIN sites s ON s.id=c.site_id "
                "WHERE e.org_id=? AND e.cabinet_id IN (%s) ORDER BY e.ts DESC LIMIT ?" % ph,
                [org] + list(cab_ids) + [limit])
    return [dict(r) for r in rows]


def alert_counts(db, org, cab_ids):
    out = {"critical": 0, "warning": 0, "info": 0, "open": 0, "acknowledged": 0}
    if not cab_ids:
        return out
    ph = ",".join("?" * len(cab_ids))
    for r in db.q("SELECT severity, state, COUNT(*) n FROM alerts WHERE org_id=? AND state!='resolved' AND cabinet_id IN (%s) "
                  "GROUP BY severity, state" % ph, [org] + list(cab_ids)):
        out[r["severity"]] += r["n"]
        out[r["state"]] += r["n"]
    return out


def site_rollup(db, org, cabs):
    sites = {}
    for r in db.q("SELECT id,name,address,lat,lon FROM sites WHERE org_id=? ORDER BY name", (org,)):
        sites[r["id"]] = {"id": r["id"], "name": r["name"], "address": r["address"], "lat": r["lat"], "lon": r["lon"], "cabinets": 0, "online": 0, "late": 0, "offline": 0, "pending": 0,
                          "problem": 0, "ready": 0, "open_alerts": 0, "temp_max": None, "health": "unknown"}
    for c in cabs:
        s = sites[c["site_id"]]
        s["cabinets"] += 1
        s[c["connection"]] += 1
        s["open_alerts"] += c["open_alerts"]
        if c["status_level"] == "ok":
            s["ready"] += 1
        if c["health"] in ("warning", "critical"):
            s["problem"] += 1
        if c["temp"] is not None:
            s["temp_max"] = c["temp"] if s["temp_max"] is None else max(s["temp_max"], c["temp"])
        rank = {"unknown": 0, "ok": 1, "warning": 2, "critical": 3}
        if rank[c["health"]] > rank[s["health"]]:
            s["health"] = c["health"]
    return list(sites.values())


def snapshot_count(db, org):
    return db.one("SELECT COUNT(*) n FROM snapshots WHERE org_id=?", (org,))["n"]
