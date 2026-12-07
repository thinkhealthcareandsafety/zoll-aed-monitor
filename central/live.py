"""Live sensor feed: leases, the pushed sensor snapshot, and the cards the page shows.

Transport is on demand. A user opening the live page renews a short lease for the cabinets in view. The Pi
learns about the lease from its next contact (the answer to a poll or a report) and, while it lasts, pushes a
small snapshot every few seconds. Without a lease nothing is pushed; the cards then show the last report."""
import json
import os
import re

from . import alerts, status as st
from .db import jloads

LEASE_SECONDS = 120          # a lease is renewed by the page every 30 s or so
PUSH_INTERVAL = 5            # seconds between pushes while a lease is active
STALE_AFTER = 20             # a pushed snapshot older than this is shown as stale
SAMPLE_KEEP = 15 * 60        # sparkline history kept
MAX_SAMPLES = 400


def _n(v, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not lo <= v <= hi:
        return None
    return float(v)


def _s(v, n):
    return "" if v is None else str(v)[:n]


def validate(d):
    """Whitelist the pushed snapshot (same field names as the Pi's GET /api/state). Unknown keys are dropped."""
    if not isinstance(d, dict):
        return None
    g = lambda k: d.get(k) if isinstance(d.get(k), dict) else {}
    lf = g("last_flash")
    au, dr, cl, ca, sy, ex, cm = g("audio"), g("door"), g("climate"), g("call"), g("sys"), g("expiry"), g("camera")
    return {
        "status": _s(d.get("status"), 32), "detail": _s(d.get("detail"), 300), "since": _n(d.get("since"), 0, 4e9),
        "period": _n(d.get("period"), 0, 1e5),
        "last_flash": {"colour": _s(lf.get("colour"), 2), "ago": _n(lf.get("ago"), 0, 1e7)} if lf else None,
        "camera": {"fps": _n(cm.get("fps"), 0, 1000), "frame_age": _n(cm.get("frame_age"), 0, 1e7)},
        "audio": {"enabled": bool(au.get("enabled", True)), "rms": _n(au.get("rms"), 0, 1e6),
                  "beeps": int(_n(au.get("beeps"), 0, 1e6) or 0)},
        "door": {"enabled": bool(dr.get("enabled", True)),
                 "state": dr.get("state") if dr.get("state") in ("open", "closed") else None,
                 "open_for": _n(dr.get("open_for"), 0, 1e8)},
        "climate": {"enabled": bool(cl.get("enabled", True)), "t": _n(cl.get("t"), -60, 150), "h": _n(cl.get("h"), 0, 100),
                    "dew": _n(cl.get("dew"), -80, 150), "error": _s(cl.get("error"), 120) or None},
        "call": {"enabled": bool(ca.get("enabled")), "state": _s(ca.get("state"), 16), "contacts": int(_n(ca.get("contacts"), 0, 1000) or 0)},
        "expiry": {"pads_days": _n(ex.get("pads_days"), -1e5, 1e5), "battery_days": _n(ex.get("battery_days"), -1e5, 1e5)},
        "sys": {"cpu": _n(sy.get("cpu"), 0, 100), "temp": _n(sy.get("temp"), -40, 150), "mem": _n(sy.get("mem"), 0, 100),
                "wifi_dbm": _n(sy.get("wifi_dbm"), -130, 0)},
    }


# ---------------------------------------------------------------- leases and storage
def request_lease(db, org_id, cabinet_ids, user_id, now):
    until = now + LEASE_SECONDS
    for cid in cabinet_ids:
        db.run("INSERT INTO live_leases(cabinet_id,org_id,until,requested_by) VALUES(?,?,?,?) "
               "ON CONFLICT(cabinet_id) DO UPDATE SET until=excluded.until, requested_by=excluded.requested_by",
               (cid, org_id, until, user_id))
    return until


def lease_seconds_left(db, cabinet_id, now):
    r = db.one("SELECT until FROM live_leases WHERE cabinet_id=?", (cabinet_id,))
    return max(0, int(r["until"] - now)) if r else 0


def lease_info(db, cabinet_id, now):
    left = lease_seconds_left(db, cabinet_id, now)
    return {"active": left > 0, "seconds": left, "interval": PUSH_INTERVAL}


def store(db, cab, data, now):
    db.run("INSERT INTO live_state(cabinet_id,org_id,ts,data_json) VALUES(?,?,?,?) "
           "ON CONFLICT(cabinet_id) DO UPDATE SET ts=excluded.ts, data_json=excluded.data_json",
           (cab["id"], cab["org_id"], now, json.dumps(data, separators=(",", ":"))))
    cl, sy, au = data["climate"], data["sys"], data["audio"]
    db.run("INSERT INTO live_samples(cabinet_id,ts,t,h,rms,cpu_temp,cpu,mem,wifi,beeps) VALUES(?,?,?,?,?,?,?,?,?,?)",
           (cab["id"], now, cl["t"], cl["h"], au["rms"], sy["temp"], sy["cpu"], sy["mem"], sy["wifi_dbm"], au["beeps"]))
    db.run("DELETE FROM live_samples WHERE cabinet_id=? AND (ts<? OR id NOT IN "
           "(SELECT id FROM live_samples WHERE cabinet_id=? ORDER BY ts DESC LIMIT ?))",
           (cab["id"], now - SAMPLE_KEEP, cab["id"], MAX_SAMPLES))


def purge_expired(db, now):
    db.run("DELETE FROM live_leases WHERE until<?", (now - 3600,))
    db.run("DELETE FROM live_samples WHERE ts<?", (now - SAMPLE_KEEP,))


# ---------------------------------------------------------------- cards
def _lvl(v, rules, metric):
    """Worst severity of the organisation/cabinet rules that this value breaks; 'ok' when none."""
    worst = "ok"
    for r in rules:
        if r["metric"] != metric:
            continue
        if (v > r["threshold"]) if r["op"] == ">" else (v < r["threshold"]):
            if r["severity"] == "critical" or worst == "ok":
                worst = r["severity"]
    return worst


WORSE = {"ok": 0, "info": 0, "unknown": 1, "warning": 2, "critical": 3}


def _worst(*levels):
    return max(levels, key=lambda x: WORSE.get(x, 1))


def from_report(state):
    """A live-shaped dict built from the last scheduled report, for cabinets nobody has pushed live data for."""
    s = dict(state)
    return {"status": s.get("status") or "", "detail": s.get("detail") or "", "last_flash": None, "camera": {},
            "audio": {"enabled": None if s.get("audio_listening") is None else bool(s["audio_listening"]), "rms": None, "beeps": None},
            "door": {"enabled": True, "state": s.get("door"), "open_for": None},
            "climate": {"enabled": True, "t": s.get("temp"), "h": s.get("humidity"), "dew": None, "error": None},
            "call": {"enabled": False, "state": "", "contacts": 0},
            "expiry": {"pads_days": s.get("pads_days"), "battery_days": s.get("battery_days")},
            "sys": {"cpu": None, "temp": s.get("cpu_temp"), "mem": None, "wifi_dbm": s.get("wifi")}}


def cards(d, rules, source, stale):
    """The sensor cards for one cabinet. Each: key, label, value, unit, level, text, detail, spark (metric name or None).
    `stale` forces every level to 'unknown' (offline or no fresh data) but keeps the last values visible."""
    out = []

    def add(key, label, value, unit, level, text, detail="", spark=None):
        out.append({"key": key, "label": label, "value": value, "unit": unit, "level": "unknown" if stale else level,
                    "text": text, "detail": detail, "spark": spark})

    s = d.get("status") or ""
    if s:
        lf = d.get("last_flash") or {}
        det = d.get("detail") or ""
        if lf.get("colour"):
            det = (det + " · " if det else "") + "last flash %s, %.0f s ago" % (lf["colour"], lf["ago"] or 0)
        add("camera", "Status light (camera)", st.TITLE.get(s, s), "", st.level_of(s), st.TITLE.get(s, s), det)
    else:
        add("camera", "Status light (camera)", None, "", "unknown", "No data")
    au = d.get("audio") or {}
    if au.get("enabled") is None:
        add("audio", "Microphone and beeps", None, "", "unknown", "No data")
    elif not au["enabled"]:
        add("audio", "Microphone and beeps", "Off", "", "warning", "Not listening")
    else:
        b = au.get("beeps")
        add("audio", "Microphone and beeps", "Listening", "", "warning" if b else "ok",
            "Beeps heard" if b else "Quiet", ("%d beep(s) in the last minute" % b if b is not None else "") +
            ((" · level %.0f" % au["rms"]) if au.get("rms") is not None else ""), "rms")
    dr = d.get("door") or {}
    if not dr.get("enabled", True) or dr.get("state") is None:
        add("door", "Door", None, "", "unknown", "No data" if dr.get("enabled", True) else "Sensor off")
    elif dr["state"] == "open":
        mins = (dr.get("open_for") or 0) / 60
        add("door", "Door", "Open", "", "warning", "Open", "open for %d min" % mins if dr.get("open_for") is not None else "")
    else:
        add("door", "Door", "Closed", "", "ok", "Closed")
    cl = d.get("climate") or {}
    if cl.get("error"):
        add("climate", "Cabinet climate", None, "", "critical", "Sensor error", cl["error"])
    elif cl.get("t") is None or cl.get("enabled") is False:
        add("climate", "Cabinet climate", None, "", "unknown", "No sensor" if cl.get("enabled") is False else "No data")
    else:
        lv = _worst(_lvl(cl["t"], rules, "temp_max"), _lvl(cl["t"], rules, "temp_min"),
                    _lvl(cl["h"], rules, "hum_max") if cl.get("h") is not None else "ok")
        det = ("%.0f %% humidity" % cl["h"] if cl.get("h") is not None else "") + \
              (" · dew point %.1f °C" % cl["dew"] if cl.get("dew") is not None else "")
        add("climate", "Cabinet climate", round(cl["t"], 1), "°C", lv, {"ok": "In range", "warning": "Out of range",
                                                                           "critical": "Out of range (critical)"}[lv], det, "t")
    ca = d.get("call") or {}
    if not ca.get("enabled"):
        add("call", "Call button", None, "", "unknown", "Not set up" if ca else "Not reported")
    else:
        stt = ca.get("state") or "idle"
        lv = "ok" if stt == "idle" else "critical" if stt in ("error", "failed") else "warning"
        add("call", "Call button", stt.capitalize(), "", lv, {"idle": "Ready"}.get(stt, stt.capitalize()),
            "%d contact(s) in the list" % ca.get("contacts", 0))
    sy = d.get("sys") or {}
    parts, lv = [], "ok"
    if sy.get("temp") is not None:
        lv = _worst(lv, _lvl(sy["temp"], rules, "cpu_temp"))
        parts.append("%.0f °C" % sy["temp"])
    if sy.get("wifi_dbm") is not None:
        lv = _worst(lv, _lvl(sy["wifi_dbm"], rules, "wifi"))
        parts.append("Wi-Fi %.0f dBm" % sy["wifi_dbm"])
    if sy.get("cpu") is not None:
        parts.append("CPU %.0f %%" % sy["cpu"])
    if sy.get("mem") is not None:
        parts.append("memory %.0f %%" % sy["mem"])
    if parts:
        add("pi", "Pi health", None if sy.get("temp") is None else round(sy["temp"], 1), "°C", lv, {"ok": "Healthy", "warning": "Check", "critical": "Problem"}[lv],
            " · ".join(parts[1:]) if sy.get("temp") is not None else " · ".join(parts), "cpu_temp")
    else:
        add("pi", "Pi health", None, "", "unknown", "No data")
    ex = d.get("expiry") or {}
    ds = [(n, ex.get(k)) for n, k in (("Pads", "pads_days"), ("Battery", "battery_days")) if ex.get(k) is not None]
    if ds:
        lv = "ok"
        for _, v in ds:
            lv = _worst(lv, "critical" if v <= 0 else "warning" if v <= 30 else "ok")
        low = min(v for _, v in ds)
        add("expiry", "Pads and battery", int(low), "days", lv, "Expired" if low <= 0 else "Due soon" if low <= 30 else "OK",
            " · ".join("%s %s" % (n, "expired" if v <= 0 else "%d days" % v) for n, v in ds))
    else:
        add("expiry", "Pads and battery", None, "", "unknown", "No dates set")
    for c in out:
        c["source"] = source
    return out


def spark(db, cabinet_id, metric, now):
    col = {"t": "t", "rms": "rms", "cpu_temp": "cpu_temp"}.get(metric)
    if not col:
        return []
    rows = db.q("SELECT ts, %s v FROM live_samples WHERE cabinet_id=? AND ts>=? AND %s IS NOT NULL ORDER BY ts" % (col, col),
                (cabinet_id, now - SAMPLE_KEEP))
    return [[round(r["ts"] - now, 1), r["v"]] for r in rows][-120:]


CAMERA_SECONDS = 30          # a camera view runs this long after its first picture, then stops by itself
CAMERA_CONNECT = 90          # how long we wait for the cabinet to send its first picture
CAMERA_INTERVAL = 2          # seconds between pictures while a camera view runs


def camera_start(db, org_id, cabinet_id, user_id, now):
    """Start (or restart) this user's camera view on one cabinet. Any view the user had on another cabinet ends,
    so one user never runs two feeds at once."""
    db.run("INSERT INTO camera_sessions(user_id,org_id,cabinet_id,requested_at,started_at,until) VALUES(?,?,?,?,NULL,?) "
           "ON CONFLICT(user_id) DO UPDATE SET org_id=excluded.org_id, cabinet_id=excluded.cabinet_id, "
           "requested_at=excluded.requested_at, started_at=NULL, until=excluded.until",
           (user_id, org_id, cabinet_id, now, now + CAMERA_CONNECT))
    request_lease(db, org_id, [cabinet_id], user_id, now)          # the Pi switches to its quick contact mode


def camera_stop(db, user_id, cabinet_id, now):
    db.run("UPDATE camera_sessions SET until=? WHERE user_id=? AND cabinet_id=? AND until>?", (now, user_id, cabinet_id, now))


def camera_picture_arrived(db, cabinet_id, now):
    """The first picture of a waiting session starts its 30 seconds."""
    db.run("UPDATE camera_sessions SET started_at=?, until=? WHERE cabinet_id=? AND started_at IS NULL AND until>?",
           (now, now + CAMERA_SECONDS, cabinet_id, now))


def camera_active(db, cabinet_id, now):
    r = db.one("SELECT MAX(until) u FROM camera_sessions WHERE cabinet_id=? AND until>?", (cabinet_id, now))
    return bool(r and r["u"])


def camera_info_for_device(db, cabinet_id, now):
    return {"active": camera_active(db, cabinet_id, now), "interval": CAMERA_INTERVAL}


def camera_state(db, user_id, cabinet_id, now):
    """What the browser shows: off (no session), connecting, live (with seconds left) or ended."""
    s = db.one("SELECT * FROM camera_sessions WHERE user_id=? AND cabinet_id=?", (user_id, cabinet_id))
    if s is None:
        return {"state": "off"}
    if s["until"] <= now:
        return {"state": "ended", "reason": "stopped" if s["started_at"] else "no_answer"}
    if s["started_at"] is None:
        return {"state": "connecting", "waited": round(now - s["requested_at"]), "timeout": CAMERA_CONNECT}
    return {"state": "live", "seconds_left": max(0, round(s["until"] - now)), "duration": CAMERA_SECONDS,
            "requested_at": s["requested_at"]}


PICTURE_MAX = 400_000
PICTURE_STALE = 30


def picture_path(data_dir, org_id, cabinet_id):
    return os.path.join(data_dir, "live", str(org_id), "%d.jpg" % cabinet_id)


def purge_pictures(data_dir, now):
    """Latest still per cabinet only; anything not refreshed for 10 minutes is deleted."""
    root = os.path.join(data_dir, "live")
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            try:
                if now - os.path.getmtime(p) > 600:
                    os.remove(p)
            except OSError:
                pass


def feed(db, cab, conn, state, now, data_dir=None, pic_enabled=False):
    """One cabinet's block for GET /api/live."""
    live = db.one("SELECT ts,data_json FROM live_state WHERE cabinet_id=?", (cab["id"],))
    rules = alerts._rules_for(db, cab)
    fresh = live is not None and now - live["ts"] <= STALE_AFTER
    if live is not None and now - live["ts"] <= 600:
        data, source, age = jloads(live["data_json"]), "live", now - live["ts"]
    else:
        data, source = from_report(state), "report"
        age = now - state["last_report_at"] if state["last_report_at"] else None
    stale = conn in ("offline", "pending") or (source == "live" and not fresh) or source == "report" and age is None
    cs = cards(data, rules, source, stale)
    for c in cs:
        c["spark"] = spark(db, cab["id"], c["spark"], now) if (c["spark"] and source == "live") else []
    pic = {"enabled": bool(pic_enabled), "age": None}
    if data_dir and pic_enabled:
        try:
            pic["age"] = round(now - os.path.getmtime(picture_path(data_dir, cab["org_id"], cab["id"])))
            pic["v"] = int(os.path.getmtime(picture_path(data_dir, cab["org_id"], cab["id"])))
        except OSError:
            pass
    return {"picture": pic, "id": cab["id"], "name": cab["name"], "site_id": cab["site_id"], "connection": conn,
            "source": source, "age": None if age is None else round(age), "stale": bool(stale),
            "lease": lease_info(db, cab["id"], now), "cards": cs}
