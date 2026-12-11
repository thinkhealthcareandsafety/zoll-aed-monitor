"""HTTP-independent request handling: App.handle(method, path, headers, body, ip) -> (status, headers, bytes).
The HTTP server in app.py is a thin wrapper, so tests call this directly."""
import json
import os
import re
import secrets
import time
import urllib.parse

from . import alerts, dashboard, devconfig, ingest, live, notify, security
from .db import audit, jloads, org_settings, DEFAULT_ORG_SETTINGS, _merge

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
STATIC = {"/": "index.html", "/fleet": "fleet.html", "/site": "site.html", "/live": "live.html", "/events": "events.html", "/login": "login.html", "/cabinet": "cabinet.html", "/config": "config.html",
          "/alerts": "alerts.html", "/admin": "admin.html"}
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".svg": "image/svg+xml", ".png": "image/png", ".woff2": "font/woff2"}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; connect-src 'self'; font-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
JSON_LIMIT = 1_000_000
CLIP_LIMIT = 25_000_000
SNAP_LIMIT = 2_000_000
IMAGE_LIMIT = 5_000_000
RAW_BODY = {"dev_clip", "dev_snapshot", "site_image_put", "dev_live_picture"}      # handlers that take the raw request body
SNAP_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{4,80}\.jpg$")
IMG_MIME = {b"\xff\xd8\xff": ("image/jpeg", ".jpg"), b"\x89PNG": ("image/png", ".png")}
COMMANDS = {"sync_now": "operator", "take_snapshot": "operator", "record_clip": "operator",
            "send_test_alert": "operator", "restart_monitor": "admin", "update_software": "admin", "rollback_software": "admin",
            "change_server": "admin", "learn_beep": "admin"}
COMMAND_TTL = 24 * 3600
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})?$")


class HttpError(Exception):
    def __init__(self, code, msg):
        self.code, self.msg = code, msg


def need(cond, msg, code=400):
    if not cond:
        raise HttpError(code, msg)


class App:
    def __init__(self, db, data_dir, cfg=None):
        self.db, self.data_dir = db, data_dir
        self.cfg = {"allow_insecure": False, "trust_proxy": True, "smtp": {}, **(cfg or {})}
        self.enroll_fail = {}          # ip -> [timestamps]
        self.routes = []
        self._routes()
        from . import extras
        extras.register(self)

    # ------------------------------------------------------------ plumbing
    def route(self, method, pattern, fn, role="viewer", auth="user"):
        self.routes.append((method, re.compile("^" + pattern + "$"), fn, role, auth))

    def secure(self, headers):
        return self.cfg["allow_insecure"] or (self.cfg["trust_proxy"] and headers.get("x-forwarded-proto") == "https")

    def client_ip(self, headers, peer):
        if self.cfg["trust_proxy"] and headers.get("x-forwarded-for"):
            return headers["x-forwarded-for"].split(",")[0].strip()[:64]
        return peer

    def handle(self, method, target, headers, body, peer="", now=None):
        now = now or time.time()
        headers = {k.lower(): v for k, v in headers.items()}
        u = urllib.parse.urlsplit(target)
        path, query = u.path, {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        ip = self.client_ip(headers, peer)
        try:
            if method == "GET" and (path in STATIC or path.startswith("/static/")):
                return self.static(path)
            if method == "GET" and path == "/healthz":
                self.db.one("SELECT 1")
                return self.json(200, {"ok": True})
            for m, rx, fn, role, auth in self.routes:
                mt = rx.match(path) if m == method else None
                if not mt:
                    continue
                ctx = {"now": now, "ip": ip, "query": query, "headers": headers, "raw": body, "user": None,
                       "device": None, "cab": None, "args": mt.groups()}
                if not self.secure(headers):
                    raise HttpError(400, "HTTPS is required.")
                if auth == "user":
                    user, csrf = security.session_user(self.db, self.cookie(headers, "aedc_session"), now)
                    need(user is not None, "Please log in.", 401)
                    if method != "GET":
                        need(secrets.compare_digest(headers.get("x-csrf-token", ""), csrf), "Bad CSRF token.", 403)
                    need(security.has_role(user["role"], role), "Your role may not do this.", 403)
                    ctx["user"] = user
                elif auth == "device":
                    hv = headers.get("authorization", "")
                    dev = security.device_for_key(self.db, hv[7:] if hv.startswith("Bearer ") else "")
                    need(dev is not None, "Unknown or revoked device key.", 401)
                    ctx["device"] = dev
                    ctx["cab"] = self.db.one("SELECT * FROM cabinets WHERE id=?", (dev["cabinet_id"],))
                data = None
                if method in ("POST", "PUT") and fn.__name__ not in RAW_BODY:
                    need(len(body) <= JSON_LIMIT, "Request too large.", 413)
                    try:
                        data = json.loads(body.decode() or "{}")
                    except ValueError:
                        raise HttpError(400, "Invalid JSON.")
                    need(isinstance(data, dict), "A JSON object is required.")
                res = fn(ctx, data)
                return res if isinstance(res, tuple) else self.json(200, res)
            raise HttpError(404, "Not found.")
        except HttpError as e:
            return self.json(e.code, {"error": e.msg})
        except ingest.BadReport as e:
            return self.json(400, {"error": str(e)})

    @staticmethod
    def cookie(headers, name):
        for part in headers.get("cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return ""

    @staticmethod
    def json(code, obj, extra=None):
        h = {"Content-Type": "application/json", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
        h.update(extra or {})
        return code, h, json.dumps(obj, separators=(",", ":")).encode()

    def static(self, path):
        name = STATIC.get(path) or path[len("/static/"):]
        full = os.path.normpath(os.path.join(WEB, name))
        if not full.startswith(WEB + os.sep) or not os.path.isfile(full):
            return self.json(404, {"error": "Not found."})
        with open(full, "rb") as f:
            data = f.read()
        return 200, {"Content-Type": MIME.get(os.path.splitext(full)[1], "application/octet-stream"),
                     "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
                     "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
                     "Cache-Control": "public, max-age=604800" if full.endswith((".woff2", ".png")) else "no-cache"}, data

    # ------------------------------------------------------------ helpers
    def cab(self, ctx, cid):
        r = self.db.one("SELECT * FROM cabinets WHERE id=? AND org_id=?", (int(cid), ctx["user"]["org_id"]))
        need(r is not None, "Cabinet not found.", 404)
        return r

    def log(self, ctx, action, ttype="", tid=None, before=None, after=None):
        u = ctx["user"]
        audit(self.db, u["org_id"], u["email"], action, ttype, tid, before, after, u["id"], ctx["ip"], ctx["now"])

    def bump(self, where, args):
        self.db.run("UPDATE cabinets SET config_version=config_version+1, updated_at=? WHERE " + where,
                    (time.time(),) + tuple(args))

    def conn_state(self, c, now):
        iv = alerts.report_interval(self.db, c)
        grace = org_settings(self.db, c["org_id"])["offline_grace_minutes"]
        return alerts.connection_state(c["last_report_at"], iv, grace, now)

    # ------------------------------------------------------------ routes
    def _routes(self):
        r = self.route
        r("POST", "/api/login", self.login, auth="login")
        r("POST", "/api/logout", self.logout)
        r("GET", "/api/me", self.me)
        r("POST", "/api/password", self.change_password)
        r("GET", "/api/fleet", self.fleet)
        r("GET", "/api/dashboard", self.dashboard)
        r("GET", r"/api/sites/(\d+)", self.site_detail)
        r("GET", r"/api/sites/(\d+)/snapshots", self.site_snapshots)
        r("GET", r"/api/sites/(\d+)/image/(photo|floorplan)", self.site_image_get)
        r("PUT", r"/api/sites/(\d+)/image/(photo|floorplan)", self.site_image_put, "admin")
        r("DELETE", r"/api/sites/(\d+)/image/(photo|floorplan)", self.site_image_delete, "admin")
        r("GET", r"/api/cabinets/(\d+)/snapshots", self.cab_snapshots)
        r("GET", r"/api/snapshots/(\d+)/image", self.snapshot_image)
        r("DELETE", r"/api/snapshots/(\d+)", self.snapshot_delete, "admin")
        r("POST", "/api/live/lease", self.live_lease)
        r("GET", "/api/live", self.live_feed)
        r("GET", r"/api/cabinets/(\d+)/live.jpg", self.live_picture_get)
        r("POST", r"/api/cabinets/(\d+)/camera/start", self.camera_start, "operator")
        r("POST", r"/api/cabinets/(\d+)/camera/stop", self.camera_stop)
        r("GET", r"/api/cabinets/(\d+)/camera", self.camera_get)
        r("GET", "/api/events", self.events_query)
        r("GET", r"/api/cabinets/(\d+)", self.cabinet_detail)
        r("GET", r"/api/cabinets/(\d+)/readings", self.readings)
        r("GET", r"/api/cabinets/(\d+)/events", self.cab_events)
        r("GET", r"/api/cabinets/(\d+)/clips", self.cab_clips)
        r("GET", r"/api/clips/(\d+)/download", self.clip_download)
        r("GET", "/api/sites", self.sites)
        r("POST", "/api/sites", self.site_create, "admin")
        r("PUT", r"/api/sites/(\d+)", self.site_update, "admin")
        r("DELETE", r"/api/sites/(\d+)", self.site_delete, "admin")
        r("POST", "/api/cabinets", self.cabinet_create, "admin")
        r("PUT", r"/api/cabinets/(\d+)", self.cabinet_update, "admin")
        r("DELETE", r"/api/cabinets/(\d+)", self.cabinet_delete, "admin")
        r("POST", r"/api/cabinets/(\d+)/enrollment", self.enrollment_create, "admin")
        r("POST", r"/api/cabinets/(\d+)/revoke-device", self.device_revoke, "admin")
        r("GET", "/api/groups", self.groups)
        r("POST", "/api/groups", self.group_create, "admin")
        r("PUT", r"/api/groups/(\d+)", self.group_update, "admin")
        r("DELETE", r"/api/groups/(\d+)", self.group_delete, "admin")
        r("POST", "/api/commands", self.command_create, "operator")
        r("GET", "/api/commands", self.commands)
        r("GET", "/api/alerts", self.alert_list)
        r("POST", r"/api/alerts/(\d+)/acknowledge", self.alert_ack, "operator")
        r("POST", r"/api/alerts/(\d+)/resolve", self.alert_resolve, "operator")
        r("GET", "/api/alert-rules", self.rules_get)
        r("PUT", "/api/alert-rules", self.rules_put, "admin")
        r("GET", "/api/org/settings", self.org_get, "admin")
        r("PUT", "/api/org/settings", self.org_put, "admin")
        r("POST", "/api/org/notify-test", self.notify_test, "admin")
        r("GET", "/api/users", self.users, "admin")
        r("POST", "/api/users", self.user_create, "admin")
        r("PUT", r"/api/users/(\d+)", self.user_update, "admin")
        r("GET", "/api/audit", self.audit_list, "admin")
        # devices (own key, never a user session)
        r("POST", "/api/v1/device/enroll", self.dev_enroll, auth="enroll")
        r("POST", "/api/v1/device/reports", self.dev_reports, auth="device")
        r("POST", "/api/v1/device/poll", self.dev_poll, auth="device")
        r("POST", "/api/v1/device/clips", self.dev_clip, auth="device")
        r("POST", "/api/v1/device/snapshots", self.dev_snapshot, auth="device")
        r("PUT", "/api/v1/device/snapshots", self.dev_snapshot, auth="device")
        r("POST", "/api/v1/device/live", self.dev_live, auth="device")
        r("POST", "/api/v1/device/live-picture", self.dev_live_picture, auth="device")

    # ---- session ----
    def login(self, ctx, d):
        tok, csrf, u = security.login(self.db, str(d.get("email", "")), str(d.get("password", "")), ctx["ip"], ctx["now"])
        if tok is None:
            raise HttpError(401, csrf)
        audit(self.db, u["org_id"], u["email"], "login", "user", u["id"], user_id=u["id"], ip=ctx["ip"], now=ctx["now"])
        cookie = "aedc_session=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d%s" % (
            tok, security.SESSION_HOURS * 3600, "" if self.cfg["allow_insecure"] else "; Secure")
        return self.json(200, {"ok": True, "csrf": csrf, "role": u["role"]}, {"Set-Cookie": cookie})

    def logout(self, ctx, d):
        security.logout(self.db, self.cookie(ctx["headers"], "aedc_session"))
        return self.json(200, {"ok": True}, {"Set-Cookie": "aedc_session=; Path=/; Max-Age=0"})

    def me(self, ctx, d):
        u = ctx["user"]
        org = self.db.one("SELECT name FROM organisations WHERE id=?", (u["org_id"],))
        return {"email": u["email"], "name": u["name"], "role": u["role"], "org": org["name"], "csrf": u["csrf"],
                "open_alerts": self.db.one("SELECT COUNT(*) n FROM alerts WHERE org_id=? AND state='open'",
                                           (u["org_id"],))["n"]}

    def change_password(self, ctx, d):
        u = ctx["user"]
        need(security.check_password(str(d.get("current", "")), u["password_hash"]), "Current password is wrong.", 403)
        p = security.password_problem(str(d.get("new", "")))
        need(not p, p)
        self.db.run("UPDATE users SET password_hash=? WHERE id=?", (security.hash_password(d["new"]), u["id"]))
        self.db.run("DELETE FROM sessions WHERE user_id=? AND csrf!=?", (u["id"], u["csrf"]))
        self.log(ctx, "password.change", "user", u["id"])
        return {"ok": True}

    # ---- fleet and cabinets ----
    def fleet(self, ctx, d):
        org, now = ctx["user"]["org_id"], ctx["now"]
        rows = self.db.q(
            "SELECT c.*, s.name AS site_name, cs.last_report_at, cs.last_contact, cs.status, cs.status_level, cs.detail, "
            "cs.door, cs.temp, cs.humidity, cs.ready_share, cs.pads_days, cs.battery_days, cs.fw_version, "
            "(SELECT COUNT(*) FROM alerts a WHERE a.cabinet_id=c.id AND a.state!='resolved') AS open_alerts, "
            "(SELECT MAX(CASE severity WHEN 'critical' THEN 2 WHEN 'warning' THEN 1 ELSE 0 END) FROM alerts a "
            " WHERE a.cabinet_id=c.id AND a.state!='resolved') AS worst "
            "FROM cabinets c JOIN sites s ON s.id=c.site_id LEFT JOIN cabinet_state cs ON cs.cabinet_id=c.id "
            "WHERE c.org_id=? ORDER BY s.name, c.name", (org,))
        out, counts = [], {"online": 0, "late": 0, "offline": 0, "pending": 0, "problem": 0}
        for c in rows:
            cs = self.conn_state(c, now)
            counts[cs] += 1
            worst = c["worst"] or 0
            if worst >= 1 or c["status_level"] in ("warning", "critical") or cs in ("late", "offline"):
                counts["problem"] += 1
            if cs == "offline" or worst == 2 or c["status_level"] == "critical":
                health = "critical"
            elif cs == "late" or worst == 1 or c["status_level"] == "warning":
                health = "warning"
            elif cs == "online":
                health = "ok"
            else:
                health = "unknown"
            groups = [g["group_id"] for g in self.db.q("SELECT group_id FROM cabinet_groups WHERE cabinet_id=?", (c["id"],))]
            out.append({"id": c["id"], "name": c["name"], "site_id": c["site_id"], "site": c["site_name"],
                        "location": c["location"], "connection": cs, "health": health, "last_report_at": c["last_report_at"],
                        "last_contact": c["last_contact"], "status": c["status"], "status_level": c["status_level"],
                        "detail": c["detail"], "door": c["door"],
                        "temp": c["temp"], "humidity": c["humidity"], "ready_share": c["ready_share"],
                        "pads_days": c["pads_days"], "battery_days": c["battery_days"], "fw_version": c["fw_version"],
                        "open_alerts": c["open_alerts"], "maintenance": (c["maintenance_until"] or 0) > now,
                        "groups": groups})
        return {"now": now, "counts": counts, "cabinets": out}

    def cabinet_detail(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        f = [x for x in self.fleet(ctx, d)["cabinets"] if x["id"] == c["id"]][0]
        dev = self.db.one("SELECT id,key_prefix,enrolled_at,fw_version,hw_info,last_ip,clock_skew FROM devices "
                          "WHERE cabinet_id=? AND revoked_at IS NULL", (c["id"],))
        cs = self.db.one("SELECT config_version_seen FROM cabinet_state WHERE cabinet_id=?", (c["id"],))
        al = self.db.q("SELECT * FROM alerts WHERE cabinet_id=? AND state!='resolved' ORDER BY opened_at DESC", (c["id"],))
        return {"cabinet": {k: c[k] for k in ("id", "site_id", "name", "location", "aed_model", "aed_serial",
                                              "pads_expiry", "battery_expiry", "config_version", "maintenance_until")},
                "state": f, "config_override": jloads(c["config_json"]),
                "config_effective": ingest.effective_config(self.db, c),
                "config_applied": bool(cs and cs["config_version_seen"] == c["config_version"]),
                "device": dict(dev) if dev else None, "alerts": [dict(a) for a in al]}

    def readings(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        try:
            hours = min(max(float(ctx["query"].get("hours", 48)), 1), 24 * 365)
        except ValueError:
            raise HttpError(400, "hours must be a number.")
        since = ctx["now"] - hours * 3600
        if hours <= 7 * 24:
            rows = self.db.q("SELECT ts,status,ready_share,temp_avg,temp_min,temp_max,hum_avg,hum_max,cpu_temp,cpu,mem,"
                             "wifi,beeps,door FROM readings WHERE cabinet_id=? AND ts>=? ORDER BY ts LIMIT 5000",
                             (c["id"], since))
            return {"bucket": "report", "rows": [dict(r) for r in rows]}
        rows = self.db.q("SELECT CAST(ts/3600 AS INT)*3600 AS ts, AVG(ready_share) ready_share, AVG(temp_avg) temp_avg, "
                         "MIN(temp_min) temp_min, MAX(temp_max) temp_max, AVG(hum_avg) hum_avg, MAX(hum_max) hum_max, "
                         "AVG(cpu_temp) cpu_temp, AVG(wifi) wifi, SUM(beeps) beeps FROM readings "
                         "WHERE cabinet_id=? AND ts>=? GROUP BY 1 ORDER BY 1 LIMIT 9000", (c["id"], since))
        return {"bucket": "hour", "rows": [dict(r) for r in rows]}

    def cab_events(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        lim = min(int(ctx["query"].get("limit", 100)), 500)
        return {"events": [dict(r) for r in self.db.q(
            "SELECT ts,level,code,message FROM events WHERE cabinet_id=? ORDER BY ts DESC LIMIT ?", (c["id"], lim))]}

    def cab_clips(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        return {"clips": [dict(r) for r in self.db.q(
            "SELECT id,clip_id,reason,started_at,duration,frames,size FROM clips WHERE cabinet_id=? "
            "ORDER BY started_at DESC LIMIT 100", (c["id"],))]}

    def clip_download(self, ctx, d):
        r = self.db.one("SELECT * FROM clips WHERE id=? AND org_id=?", (int(ctx["args"][0]), ctx["user"]["org_id"]))
        need(r is not None and os.path.isfile(r["path"]), "Clip not found.", 404)
        with open(r["path"], "rb") as f:
            data = f.read()
        return 200, {"Content-Type": "application/zip", "X-Content-Type-Options": "nosniff",
                     "Content-Disposition": 'attachment; filename="clip-%d.zip"' % r["id"]}, data

    # ---- sites ----
    def sites(self, ctx, d):
        rows = self.db.q("SELECT s.*, (SELECT COUNT(*) FROM cabinets c WHERE c.site_id=s.id) AS cabinets FROM sites s "
                         "WHERE org_id=? ORDER BY name", (ctx["user"]["org_id"],))
        return {"sites": [{**{k: r[k] for k in ("id", "name", "address", "timezone", "notes", "cabinets", "lat", "lon")},
                           "config": jloads(r["config_json"]), "contacts": jloads(r["contacts_json"], [])} for r in rows]}

    @staticmethod
    def _site_fields(d):
        out = {}
        for k, n in (("name", 80), ("address", 200), ("timezone", 64), ("notes", 1000)):
            if k in d:
                need(isinstance(d[k], str), "%s must be text." % k)
                out[k] = d[k].strip()[:n]
        if "name" in out:
            need(out["name"], "A site needs a name.")
        if "lat" in d or "lon" in d:                    # map position: both numbers, or both null to clear it
            lat, lon = d.get("lat"), d.get("lon")
            if lat is None and lon is None:
                out["lat"] = out["lon"] = None
            else:
                ok = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (lat, lon))
                need(ok and -90 <= lat <= 90 and -180 <= lon <= 180, "The map position needs a latitude (-90 to 90) and a longitude (-180 to 180).")
                out["lat"], out["lon"] = round(float(lat), 6), round(float(lon), 6)
        if "contacts" in d:
            cs = d["contacts"]
            need(isinstance(cs, list) and len(cs) <= 20, "contacts must be a list of at most 20.")
            clean = []
            for c in cs:
                need(isinstance(c, dict), "Each contact must be an object.")
                row = {k: str(c.get(k, "")).strip()[:n] for k, n in (("name", 80), ("role", 80), ("phone", 40), ("email", 120))}
                need(row["name"], "Each contact needs a name.")
                need(not row["email"] or re.match(r"^[^@\s]+@[^@\s]+$", row["email"]), "Bad contact e-mail.")
                clean.append(row)
            out["contacts_json"] = json.dumps(clean)
        if "config" in d:
            p = devconfig.validate(d["config"])
            need(not p, "; ".join(p))
            out["config_json"] = json.dumps(d["config"], sort_keys=True)
        return out

    def site_create(self, ctx, d):
        f = self._site_fields(d)
        need(f.get("name"), "A site needs a name.")
        now = ctx["now"]
        try:
            cur = self.db.run("INSERT INTO sites(org_id,name,address,timezone,notes,config_json,lat,lon,created_at,updated_at) "
                              "VALUES(?,?,?,?,?,?,?,?,?,?)", (ctx["user"]["org_id"], f["name"], f.get("address", ""),
                                                              f.get("timezone", "UTC"), f.get("notes", ""),
                                                              f.get("config_json", "{}"), f.get("lat"), f.get("lon"), now, now))
        except Exception as e:
            need("UNIQUE" not in str(e), "A site with this name exists.", 409)
            raise
        self.log(ctx, "site.create", "site", cur.lastrowid, after=f)
        return {"id": cur.lastrowid}

    def site_update(self, ctx, d):
        sid = int(ctx["args"][0])
        before = self.db.one("SELECT * FROM sites WHERE id=? AND org_id=?", (sid, ctx["user"]["org_id"]))
        need(before, "Site not found.", 404)
        f = self._site_fields(d)
        need(f, "Nothing to change.")
        sets = ", ".join("%s=?" % k for k in f)
        self.db.run("UPDATE sites SET %s, updated_at=? WHERE id=?" % sets, tuple(f.values()) + (ctx["now"], sid))
        if "config_json" in f:
            self.bump("site_id=?", (sid,))
        self.log(ctx, "site.update", "site", sid, {k: before[k] for k in f}, f)
        return {"ok": True}

    def site_delete(self, ctx, d):
        sid = int(ctx["args"][0])
        s = self.db.one("SELECT * FROM sites WHERE id=? AND org_id=?", (sid, ctx["user"]["org_id"]))
        need(s, "Site not found.", 404)
        need(not self.db.one("SELECT 1 FROM cabinets WHERE site_id=?", (sid,)), "Remove or move its cabinets first.", 409)
        imgs = self.db.q("SELECT path FROM site_images WHERE site_id=?", (sid,))
        self.db.run("DELETE FROM sites WHERE id=?", (sid,))
        for i in imgs:
            self._rm(i["path"])
        self.log(ctx, "site.delete", "site", sid, before={"name": s["name"]})
        return {"ok": True}

    # ---- cabinets ----
    def _cab_fields(self, ctx, d):
        out = {}
        for k, n in (("name", 80), ("location", 200), ("aed_model", 80), ("aed_serial", 80)):
            if k in d:
                need(isinstance(d[k], str), "%s must be text." % k)
                out[k] = d[k].strip()[:n]
        for k in ("pads_expiry", "battery_expiry"):
            if k in d:
                need(isinstance(d[k], str) and DATE_RE.match(d[k]), "%s must be YYYY-MM-DD or empty." % k)
                out[k] = d[k]
        if "site_id" in d:
            need(self.db.one("SELECT 1 FROM sites WHERE id=? AND org_id=?", (d["site_id"], ctx["user"]["org_id"])),
                 "Unknown site.")
            out["site_id"] = int(d["site_id"])
        if "maintenance_until" in d:
            need(isinstance(d["maintenance_until"], (int, float)), "maintenance_until must be a time.")
            out["maintenance_until"] = float(d["maintenance_until"])
        if "config" in d:
            p = devconfig.validate(d["config"])
            need(not p, "; ".join(p))
            out["config_json"] = json.dumps(d["config"], sort_keys=True)
        return out

    def cabinet_create(self, ctx, d):
        f = self._cab_fields(ctx, d)
        need(f.get("name") and f.get("site_id"), "A cabinet needs a name and a site.")
        cols = ["org_id", "created_at", "updated_at"] + list(f)
        try:
            cur = self.db.run("INSERT INTO cabinets(%s) VALUES(%s)" % (",".join(cols), ",".join("?" * len(cols))),
                              [ctx["user"]["org_id"], ctx["now"], ctx["now"]] + list(f.values()))
        except Exception as e:
            need("UNIQUE" not in str(e), "A cabinet with this name exists at that site.", 409)
            raise
        self.log(ctx, "cabinet.create", "cabinet", cur.lastrowid, after=f)
        return {"id": cur.lastrowid}

    def cabinet_update(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        f = self._cab_fields(ctx, d)
        need(f, "Nothing to change.")
        sets = ", ".join("%s=?" % k for k in f)
        bump = ", config_version=config_version+1" if ("config_json" in f or "site_id" in f) else ""
        self.db.run("UPDATE cabinets SET %s%s, updated_at=? WHERE id=?" % (sets, bump),
                    tuple(f.values()) + (ctx["now"], c["id"]))
        self.log(ctx, "cabinet.update", "cabinet", c["id"], {k: c[k] for k in f}, f)
        return {"ok": True}

    def cabinet_delete(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        clips = self.db.q("SELECT path FROM clips WHERE cabinet_id=? UNION SELECT path FROM snapshots WHERE cabinet_id=?",
                          (c["id"], c["id"]))
        self.db.run("DELETE FROM cabinets WHERE id=?", (c["id"],))
        for r in clips:
            try:
                os.remove(r["path"])
            except OSError:
                pass
        self.log(ctx, "cabinet.delete", "cabinet", c["id"], before={"name": c["name"]})
        return {"ok": True}

    def enrollment_create(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        token = security.new_token("aede_")
        exp = ctx["now"] + 24 * 3600
        self.db.run("INSERT INTO enrollment_tokens(org_id,cabinet_id,token_hash,expires_at,created_by,created_at) "
                    "VALUES(?,?,?,?,?,?)", (c["org_id"], c["id"], security.sha(token), exp, ctx["user"]["id"], ctx["now"]))
        self.log(ctx, "device.enrollment_token", "cabinet", c["id"])
        return {"token": token, "expires_at": exp, "note": "Shown once. Valid 24 hours, one use."}

    def device_revoke(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        n = self.db.run("UPDATE devices SET revoked_at=? WHERE cabinet_id=? AND revoked_at IS NULL",
                        (ctx["now"], c["id"])).rowcount
        self.log(ctx, "device.revoke", "cabinet", c["id"])
        return {"revoked": n}

    # ---- groups ----
    def groups(self, ctx, d):
        out = []
        for g in self.db.q("SELECT * FROM groups WHERE org_id=? ORDER BY name", (ctx["user"]["org_id"],)):
            out.append({"id": g["id"], "name": g["name"], "cabinets": [r["cabinet_id"] for r in self.db.q(
                "SELECT cabinet_id FROM cabinet_groups WHERE group_id=?", (g["id"],))]})
        return {"groups": out}

    def _members(self, ctx, g, ids):
        need(isinstance(ids, list), "cabinets must be a list.")
        ids = [int(i) for i in ids]
        ok = {r["id"] for r in self.db.q("SELECT id FROM cabinets WHERE org_id=?", (ctx["user"]["org_id"],))}
        need(all(i in ok for i in ids), "Unknown cabinet in the list.")
        self.db.run("DELETE FROM cabinet_groups WHERE group_id=?", (g,))
        for i in ids:
            self.db.run("INSERT OR IGNORE INTO cabinet_groups(cabinet_id,group_id) VALUES(?,?)", (i, g))
        return ids

    def group_create(self, ctx, d):
        name = str(d.get("name", "")).strip()[:80]
        need(name, "A group needs a name.")
        try:
            cur = self.db.run("INSERT INTO groups(org_id,name) VALUES(?,?)", (ctx["user"]["org_id"], name))
        except Exception as e:
            need("UNIQUE" not in str(e), "A group with this name exists.", 409)
            raise
        ids = self._members(ctx, cur.lastrowid, d.get("cabinets", []))
        self.log(ctx, "group.create", "group", cur.lastrowid, after={"name": name, "cabinets": ids})
        return {"id": cur.lastrowid}

    def group_update(self, ctx, d):
        gid = int(ctx["args"][0])
        g = self.db.one("SELECT * FROM groups WHERE id=? AND org_id=?", (gid, ctx["user"]["org_id"]))
        need(g, "Group not found.", 404)
        before = {"name": g["name"], "cabinets": [r["cabinet_id"] for r in self.db.q(
            "SELECT cabinet_id FROM cabinet_groups WHERE group_id=?", (gid,))]}
        if "name" in d:
            self.db.run("UPDATE groups SET name=? WHERE id=?", (str(d["name"]).strip()[:80], gid))
        if "cabinets" in d:
            self._members(ctx, gid, d["cabinets"])
        self.log(ctx, "group.update", "group", gid, before, d)
        return {"ok": True}

    def group_delete(self, ctx, d):
        gid = int(ctx["args"][0])
        g = self.db.one("SELECT * FROM groups WHERE id=? AND org_id=?", (gid, ctx["user"]["org_id"]))
        need(g, "Group not found.", 404)
        self.db.run("DELETE FROM groups WHERE id=?", (gid,))
        self.log(ctx, "group.delete", "group", gid, before={"name": g["name"]})
        return {"ok": True}

    # ---- commands to one device or a group of devices ----
    def command_create(self, ctx, d):
        t = d.get("type")
        need(t in COMMANDS, "Unknown command.")
        need(security.has_role(ctx["user"]["role"], COMMANDS[t]), "Your role may not send this command.", 403)
        args = d.get("args") or {}
        need(isinstance(args, dict), "args must be an object.")
        if t == "record_clip":
            sec = args.get("seconds", 30)
            need(isinstance(sec, (int, float)) and not isinstance(sec, bool) and 5 <= sec <= 300, "seconds must be 5 to 300.")
            args = {"seconds": sec}
        elif t == "change_server":
            url = str(args.get("url", "")).strip().rstrip("/")
            need(re.match(r"^https://[A-Za-z0-9.-]+(:\d{1,5})?$", url), "The new address must look like https://aed.example.com")
            args = {"url": url}
        elif t == "learn_beep":           # listen for a while, find the AED's chirp bursts, set the detector by itself
            rules = {"minutes": (30, 240, 120), "chirps": (2, 20, 6), "burst_seconds": (2, 120, 60),
                     "interval_minutes": (5, 240, 30)}
            out = {}
            for k, (lo, hi, dflt) in rules.items():
                v = args.get(k, dflt)
                need(isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi,
                     "%s must be %s to %s." % (k, lo, hi))
                out[k] = int(v) if k != "burst_seconds" else v
            need(out["minutes"] >= out["interval_minutes"] * 1.5,
                 "Listen at least 1.5 times the time between bursts, so two bursts are heard.")
            args = out
        else:
            args = {}
        tg = d.get("targets") or {}
        need(isinstance(tg, dict), "targets must be an object.")
        org = ctx["user"]["org_id"]
        ids = set(int(i) for i in tg.get("cabinets", []))
        if tg.get("site_id"):
            ids |= {r["id"] for r in self.db.q("SELECT id FROM cabinets WHERE site_id=? AND org_id=?", (tg["site_id"], org))}
        if tg.get("group_id"):
            ids |= {r["cabinet_id"] for r in self.db.q(
                "SELECT cg.cabinet_id FROM cabinet_groups cg JOIN groups g ON g.id=cg.group_id WHERE g.id=? AND g.org_id=?",
                (tg["group_id"], org))}
        ids &= {r["id"] for r in self.db.q("SELECT id FROM cabinets WHERE org_id=?", (org,))}
        need(ids, "No cabinets selected.")
        batch = secrets.token_hex(6)
        for i in sorted(ids):
            self.db.run("INSERT INTO commands(org_id,cabinet_id,type,args_json,batch,created_by,created_at,expires_at) "
                        "VALUES(?,?,?,?,?,?,?,?)", (org, i, t, json.dumps(args), batch, ctx["user"]["id"], ctx["now"],
                                                    ctx["now"] + COMMAND_TTL))
        self.log(ctx, "command." + t, "cabinet", None, after={"cabinets": sorted(ids), "args": args, "batch": batch})
        return {"batch": batch, "cabinets": sorted(ids)}

    def commands(self, ctx, d):
        q, a = "SELECT * FROM commands WHERE org_id=?", [ctx["user"]["org_id"]]
        if ctx["query"].get("cabinet_id"):
            q += " AND cabinet_id=?"
            a.append(int(ctx["query"]["cabinet_id"]))
        rows = self.db.q(q + " ORDER BY id DESC LIMIT 100", a)
        return {"commands": [{k: r[k] for k in ("id", "cabinet_id", "type", "state", "batch", "created_at", "delivered_at",
                                                "finished_at", "result")} for r in rows]}

    # ---- alerts ----
    def alert_list(self, ctx, d):
        q, a = ("SELECT a.*, c.name AS cabinet, s.name AS site, u1.email AS ack_by, u2.email AS resolved_by_email "
                "FROM alerts a JOIN cabinets c ON c.id=a.cabinet_id JOIN sites s ON s.id=c.site_id "
                "LEFT JOIN users u1 ON u1.id=a.acknowledged_by LEFT JOIN users u2 ON u2.id=a.resolved_by "
                "WHERE a.org_id=?"), [ctx["user"]["org_id"]]
        st = ctx["query"].get("state", "active")
        if st == "active":
            q += " AND a.state!='resolved'"
        elif st in ("open", "acknowledged", "resolved"):
            q += " AND a.state=?"
            a.append(st)
        if ctx["query"].get("cabinet_id"):
            q += " AND a.cabinet_id=?"
            a.append(int(ctx["query"]["cabinet_id"]))
        rows = self.db.q(q + " ORDER BY CASE a.state WHEN 'open' THEN 0 WHEN 'acknowledged' THEN 1 ELSE 2 END, "
                             "a.opened_at DESC LIMIT ?", a + [min(int(ctx["query"].get("limit", 200)), 1000)])
        return {"alerts": [dict(r) for r in rows]}

    def alert_ack(self, ctx, d):
        aid = int(ctx["args"][0])
        need(alerts.acknowledge(self.db, ctx["user"]["org_id"], aid, ctx["user"]["id"], str(d.get("note", "")), ctx["now"]),
             "Alert not found or not open.", 409)
        self.log(ctx, "alert.acknowledge", "alert", aid, after={"note": str(d.get("note", ""))[:500]})
        return {"ok": True}

    def alert_resolve(self, ctx, d):
        aid = int(ctx["args"][0])
        need(alerts.resolve(self.db, ctx["user"]["org_id"], aid, ctx["user"]["id"], str(d.get("note", "")), ctx["now"]),
             "Alert not found or already resolved.", 409)
        self.log(ctx, "alert.resolve", "alert", aid, after={"note": str(d.get("note", ""))[:500]})
        return {"ok": True}

    def rules_get(self, ctx, d):
        rows = self.db.q("SELECT * FROM alert_rules WHERE org_id=? ORDER BY metric, op, severity", (ctx["user"]["org_id"],))
        return {"rules": [{k: r[k] for k in ("id", "cabinet_id", "metric", "op", "threshold", "severity", "enabled")}
                          for r in rows], "metrics": alerts.METRIC_LABEL}

    def rules_put(self, ctx, d):
        org = ctx["user"]["org_id"]
        before = self.rules_get(ctx, d)["rules"]
        new = d.get("rules")
        need(isinstance(new, list) and len(new) <= 100, "rules must be a list.")
        clean = []
        for r in new:
            need(isinstance(r, dict) and r.get("metric") in alerts.METRIC_LABEL and r.get("op") in (">", "<") and
                 r.get("severity") in ("warning", "critical") and isinstance(r.get("threshold"), (int, float)),
                 "Each rule needs metric, op, threshold and severity.")
            cid = r.get("cabinet_id")
            need(cid is None or self.db.one("SELECT 1 FROM cabinets WHERE id=? AND org_id=?", (cid, org)), "Unknown cabinet.")
            clean.append((org, cid, r["metric"], r["op"], float(r["threshold"]), r["severity"],
                          1 if r.get("enabled", True) else 0))
        with self.db.tx() as c:
            c.execute("DELETE FROM alert_rules WHERE org_id=?", (org,))
            for row in clean:
                c.execute("INSERT OR REPLACE INTO alert_rules(org_id,cabinet_id,metric,op,threshold,severity,enabled) "
                          "VALUES(?,?,?,?,?,?,?)", row)
        self.log(ctx, "alert_rules.update", "org", org, before, self.rules_get(ctx, d)["rules"])
        return {"ok": True}

    # ---- organisation settings ----
    def org_get(self, ctx, d):
        org = ctx["user"]["org_id"]
        o = self.db.one("SELECT * FROM organisations WHERE id=?", (org,))
        return {"name": o["name"], "settings": org_settings(self.db, org), "default_config": jloads(o["default_config_json"]),
                "config_defaults": devconfig.DEFAULTS, "smtp_configured": bool(self.cfg["smtp"].get("host"))}

    def notify_test(self, ctx, d):
        """Send one test message now, to the addresses and webhook typed in the form (saved or not), and report what happened."""
        emails, url = d.get("emails") or [], (d.get("webhook_url") or "").strip()
        need(isinstance(emails, list) and len(emails) <= 10 and all(isinstance(e, str) and "@" in e and len(e) < 200 for e in emails),
             "Bad e-mail list.")
        need(not url or url.startswith("https://"), "The webhook must be an https:// address.")
        need(emails or url, "Enter an e-mail address or a webhook address first.")
        last = getattr(self, "_notify_test_at", 0)
        need(ctx["now"] - last >= 5, "Please wait a few seconds between tests.", 429)
        self._notify_test_at = ctx["now"]
        payload = {"kind": "test", "alert_id": 0, "severity": "info", "title": "Test message from AED Central",
                   "detail": "If you can read this, alerts will reach you here.", "cabinet": "-", "site": "-", "rule": "test",
                   "opened_at": ctx["now"], "state": "test"}
        sent, errors = [], []
        for name, ok in (("e-mail", emails), ("webhook", url)):
            if not ok:
                continue
            try:
                if name == "e-mail":
                    notify._send_mail(self.cfg["smtp"], emails, payload)
                else:
                    notify._post_webhook(url, payload)
                sent.append(name)
            except Exception as e:                                # the reason is shown to the administrator
                errors.append("%s: %s" % (name, str(e)[:200] or type(e).__name__))
        self.log(ctx, "org.notify_test", "org", ctx["user"]["org_id"], None, {"sent": sent, "errors": errors})
        return {"ok": not errors, "sent": sent, "errors": errors}

    def org_put(self, ctx, d):
        org = ctx["user"]["org_id"]
        before = self.org_get(ctx, d)
        if "settings" in d:
            need(isinstance(d["settings"], dict), "settings must be an object.")
            s = _merge(json.loads(json.dumps(DEFAULT_ORG_SETTINGS)), d["settings"])
            for k, v in s["retention_days"].items():
                need(isinstance(v, int) and 0 <= v <= 3650, "Retention for %s must be 0 to 3650 days." % k)
            need(isinstance(s["max_snapshots_per_cabinet"], int) and 0 <= s["max_snapshots_per_cabinet"] <= 100000,
                 "Pictures per cabinet must be 0 to 100000.")
            need(isinstance(s["offline_grace_minutes"], int) and 0 <= s["offline_grace_minutes"] <= 120,
                 "Grace is 0 to 120 minutes.")
            n = s["notify"]
            need(isinstance(n["emails"], list) and all(isinstance(e, str) and "@" in e for e in n["emails"]), "Bad e-mail list.")
            need(not n["webhook_url"] or n["webhook_url"].startswith("https://"), "The webhook must be an https:// address.")
            self.db.run("UPDATE organisations SET settings_json=? WHERE id=?", (json.dumps(s), org))
        if "default_config" in d:
            p = devconfig.validate(d["default_config"])
            need(not p, "; ".join(p))
            self.db.run("UPDATE organisations SET default_config_json=? WHERE id=?", (json.dumps(d["default_config"]), org))
            self.bump("org_id=?", (org,))
        self.log(ctx, "org.settings", "org", org,
                 {"settings": before["settings"], "default_config": before["default_config"]},
                 {"settings": d.get("settings"), "default_config": d.get("default_config")})
        return {"ok": True}

    # ---- users and audit ----
    def users(self, ctx, d):
        return {"users": [{k: r[k] for k in ("id", "email", "name", "role", "active", "last_login")} for r in self.db.q(
            "SELECT * FROM users WHERE org_id=? ORDER BY email", (ctx["user"]["org_id"],))]}

    def user_create(self, ctx, d):
        email = str(d.get("email", "")).strip().lower()
        need(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email), "A valid e-mail is required.")
        need(d.get("role") in security.ROLES, "Role must be viewer, operator or admin.")
        p = security.password_problem(str(d.get("password", "")))
        need(not p, p)
        try:
            cur = self.db.run("INSERT INTO users(org_id,email,name,password_hash,role,created_at) VALUES(?,?,?,?,?,?)",
                              (ctx["user"]["org_id"], email, str(d.get("name", ""))[:80], security.hash_password(d["password"]),
                               d["role"], ctx["now"]))
        except Exception as e:
            need("UNIQUE" not in str(e), "That e-mail is already used.", 409)
            raise
        self.log(ctx, "user.create", "user", cur.lastrowid, after={"email": email, "role": d["role"]})
        return {"id": cur.lastrowid}

    def user_update(self, ctx, d):
        uid = int(ctx["args"][0])
        u = self.db.one("SELECT * FROM users WHERE id=? AND org_id=?", (uid, ctx["user"]["org_id"]))
        need(u, "User not found.", 404)
        sets, args, before, after = [], [], {}, {}
        if "role" in d:
            need(d["role"] in security.ROLES, "Bad role.")
            sets.append("role=?")
            args.append(d["role"])
            before["role"], after["role"] = u["role"], d["role"]
        if "active" in d:
            sets.append("active=?")
            args.append(1 if d["active"] else 0)
            before["active"], after["active"] = u["active"], int(bool(d["active"]))
        if "password" in d:
            p = security.password_problem(str(d["password"]))
            need(not p, p)
            sets.append("password_hash=?")
            args.append(security.hash_password(d["password"]))
            after["password"] = "reset"
        need(sets, "Nothing to change.")
        if uid == ctx["user"]["id"]:
            need(d.get("role", "admin") == "admin" and d.get("active", True), "You cannot demote or disable yourself.")
        self.db.run("UPDATE users SET %s WHERE id=?" % ",".join(sets), args + [uid])
        if ("active" in d and not d["active"]) or "password" in d or "role" in d:
            self.db.run("DELETE FROM sessions WHERE user_id=?", (uid,))
        self.log(ctx, "user.update", "user", uid, before, after)
        return {"ok": True}

    def audit_list(self, ctx, d):
        q, a = "SELECT * FROM audit_log WHERE org_id=?", [ctx["user"]["org_id"]]
        if ctx["query"].get("before"):
            q += " AND id<?"
            a.append(int(ctx["query"]["before"]))
        rows = self.db.q(q + " ORDER BY id DESC LIMIT ?", a + [min(int(ctx["query"].get("limit", 100)), 500)])
        return {"entries": [{**{k: r[k] for k in ("id", "ts", "actor", "action", "target_type", "target_id", "ip")},
                             "before": jloads(r["before_json"], None), "after": jloads(r["after_json"], None)}
                            for r in rows]}

    # ---- dashboard, site pages, snapshots, live feed ----
    @staticmethod
    def _rm(path):
        try:
            os.remove(path)
        except OSError:
            pass

    def _clamp_hours(self, ctx, default=48):
        try:
            return int(min(max(float(ctx["query"].get("hours", default)), 6), 24 * 90))
        except ValueError:
            raise HttpError(400, "hours must be a number.")

    def dashboard(self, ctx, d):
        org, now = ctx["user"]["org_id"], ctx["now"]
        fl = self.fleet(ctx, d)
        cabs = fl["cabinets"]
        ids = [c["id"] for c in cabs]
        counts = dict(fl["counts"])
        counts["total"] = len(cabs)
        counts["ready"] = sum(1 for c in cabs if c["status"] == "READY" and c["connection"] in ("online", "late"))
        return {"now": now, "counts": counts, "alerts": dashboard.alert_counts(self.db, org, ids),
                "trends": dashboard.trends(self.db, org, ids, now, self._clamp_hours(ctx)),
                "sites": dashboard.site_rollup(self.db, org, cabs), "sensors": dashboard.sensor_health(self.db, org, cabs, now),
                "expiry": dashboard.expiry_due(cabs), "events": dashboard.recent_events(self.db, org, ids),
                "snapshots": dashboard.snapshot_count(self.db, org)}

    def _site(self, ctx, sid):
        s = self.db.one("SELECT * FROM sites WHERE id=? AND org_id=?", (int(sid), ctx["user"]["org_id"]))
        need(s is not None, "Site not found.", 404)
        return s

    def site_detail(self, ctx, d):
        s = self._site(ctx, ctx["args"][0])
        org, now = ctx["user"]["org_id"], ctx["now"]
        cabs = dashboard._rows(self, ctx, s["id"])
        ids = [c["id"] for c in cabs]
        al = []
        if ids:
            al = self.db.q("SELECT a.*, c.name AS cabinet FROM alerts a JOIN cabinets c ON c.id=a.cabinet_id "
                           "WHERE a.org_id=? AND a.state!='resolved' AND a.cabinet_id IN (%s) ORDER BY a.opened_at DESC LIMIT 50"
                           % ",".join("?" * len(ids)), [org] + ids)
        imgs = {r["kind"]: r["updated_at"] for r in self.db.q("SELECT kind,updated_at FROM site_images WHERE site_id=?", (s["id"],))}
        return {"now": now, "site": {k: s[k] for k in ("id", "name", "address", "timezone", "notes", "lat", "lon")},
                "contacts": jloads(s["contacts_json"], []), "images": imgs, "cabinets": cabs,
                "alerts": [dict(a) for a in al], "events": dashboard.recent_events(self.db, org, ids, 20),
                "trends": dashboard.trends(self.db, org, ids, now, self._clamp_hours(ctx)),
                "sensors": dashboard.sensor_health(self.db, org, cabs, now),
                "counts": {"cabinets": len(cabs), "snapshots": self.db.one(
                    "SELECT COUNT(*) n FROM snapshots WHERE org_id=? AND cabinet_id IN (SELECT id FROM cabinets WHERE site_id=?)",
                    (org, s["id"]))["n"]}}

    def _snap_list(self, ctx, where, args):
        try:
            lim = min(max(int(ctx["query"].get("limit", 48)), 1), 200)
            before = float(ctx["query"]["before"]) if ctx["query"].get("before") else None
        except ValueError:
            raise HttpError(400, "Bad limit or before.")
        q = ("SELECT n.id,n.cabinet_id,c.name AS cabinet,n.name,n.ts,n.tag,n.size,e.message,e.level FROM snapshots n "
             "JOIN cabinets c ON c.id=n.cabinet_id LEFT JOIN events e ON e.cabinet_id=n.cabinet_id AND e.device_event_id=n.device_event_id "
             "WHERE n.org_id=? AND " + where)
        a = [ctx["user"]["org_id"]] + list(args)
        if ctx["query"].get("cabinet_id"):
            q += " AND n.cabinet_id=?"
            a.append(int(ctx["query"]["cabinet_id"]))
        if before is not None:
            q += " AND n.ts<?"
            a.append(before)
        rows = self.db.q(q + " ORDER BY n.ts DESC LIMIT ?", a + [lim])
        return {"snapshots": [dict(r) for r in rows]}

    def site_snapshots(self, ctx, d):
        s = self._site(ctx, ctx["args"][0])
        return self._snap_list(ctx, "c.site_id=?", (s["id"],))

    def cab_snapshots(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        return self._snap_list(ctx, "n.cabinet_id=?", (c["id"],))

    def snapshot_image(self, ctx, d):
        r = self.db.one("SELECT path FROM snapshots WHERE id=? AND org_id=?", (int(ctx["args"][0]), ctx["user"]["org_id"]))
        need(r is not None and os.path.isfile(r["path"]), "Picture not found.", 404)
        with open(r["path"], "rb") as f:
            data = f.read()
        return 200, {"Content-Type": "image/jpeg", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600",
                     "Content-Security-Policy": "default-src 'none'"}, data

    def snapshot_delete(self, ctx, d):
        r = self.db.one("SELECT * FROM snapshots WHERE id=? AND org_id=?", (int(ctx["args"][0]), ctx["user"]["org_id"]))
        need(r is not None, "Picture not found.", 404)
        self.db.run("DELETE FROM snapshots WHERE id=?", (r["id"],))
        self._rm(r["path"])
        self.log(ctx, "snapshot.delete", "snapshot", r["id"], before={"name": r["name"], "cabinet_id": r["cabinet_id"]})
        return {"ok": True}

    def site_image_get(self, ctx, d):
        s = self._site(ctx, ctx["args"][0])
        r = self.db.one("SELECT * FROM site_images WHERE site_id=? AND kind=?", (s["id"], ctx["args"][1]))
        need(r is not None and os.path.isfile(r["path"]), "No picture stored.", 404)
        with open(r["path"], "rb") as f:
            data = f.read()
        return 200, {"Content-Type": r["mime"], "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-cache",
                     "Content-Security-Policy": "default-src 'none'"}, data

    def site_image_put(self, ctx, d):
        s, kind, raw = self._site(ctx, ctx["args"][0]), ctx["args"][1], ctx["raw"]
        need(0 < len(raw) <= IMAGE_LIMIT, "The picture must be a JPEG or PNG of at most 5 MB.", 413)
        found = [v for k, v in IMG_MIME.items() if raw.startswith(k)]
        need(found, "Only JPEG and PNG pictures are accepted.")
        mime, ext = found[0]
        folder = os.path.join(self.data_dir, "site_images", str(s["org_id"]))
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "%d_%s%s" % (s["id"], kind, ext))
        old = self.db.one("SELECT path FROM site_images WHERE site_id=? AND kind=?", (s["id"], kind))
        with open(path, "wb") as f:
            f.write(raw)
        if old and old["path"] != path:
            self._rm(old["path"])
        self.db.run("INSERT INTO site_images(site_id,kind,org_id,mime,size,path,updated_at) VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(site_id,kind) DO UPDATE SET mime=excluded.mime,size=excluded.size,path=excluded.path,"
                    "updated_at=excluded.updated_at", (s["id"], kind, s["org_id"], mime, len(raw), path, ctx["now"]))
        self.log(ctx, "site.image", "site", s["id"], after={"kind": kind, "size": len(raw)})
        return {"ok": True}

    def site_image_delete(self, ctx, d):
        s = self._site(ctx, ctx["args"][0])
        r = self.db.one("SELECT path FROM site_images WHERE site_id=? AND kind=?", (s["id"], ctx["args"][1]))
        need(r is not None, "No picture stored.", 404)
        self.db.run("DELETE FROM site_images WHERE site_id=? AND kind=?", (s["id"], ctx["args"][1]))
        self._rm(r["path"])
        self.log(ctx, "site.image_delete", "site", s["id"], after={"kind": ctx["args"][1]})
        return {"ok": True}

    def camera_start(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        need(ingest.effective_config(self.db, c)["live_picture"]["enabled"],
             "The live camera is switched off for this cabinet. An administrator can allow it.", 409)
        live.camera_start(self.db, c["org_id"], c["id"], ctx["user"]["id"], ctx["now"])
        self.log(ctx, "camera.view", "cabinet", c["id"])
        return live.camera_state(self.db, ctx["user"]["id"], c["id"], ctx["now"])

    def camera_stop(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        live.camera_stop(self.db, ctx["user"]["id"], c["id"], ctx["now"])
        return live.camera_state(self.db, ctx["user"]["id"], c["id"], ctx["now"])

    def camera_get(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        out = live.camera_state(self.db, ctx["user"]["id"], c["id"], ctx["now"])
        out["allowed"] = bool(ingest.effective_config(self.db, c)["live_picture"]["enabled"])
        out["can_start"] = security.has_role(ctx["user"]["role"], "operator")
        path = live.picture_path(self.data_dir, c["org_id"], c["id"])
        if out["state"] == "live" and os.path.isfile(path):
            mt = os.path.getmtime(path)
            out["picture"] = {"v": int(mt * 1000), "age": round(ctx["now"] - mt, 1)}
        return out

    def events_query(self, ctx, d):
        """Events of the organisation with filters and sorting, for the Events pages."""
        q = ctx["query"]
        where, a = ["e.org_id=?"], [ctx["user"]["org_id"]]
        if q.get("cabinet_id"):
            where.append("e.cabinet_id=?")
            a.append(int(q["cabinet_id"]))
        if q.get("site_id"):
            where.append("c.site_id=?")
            a.append(int(q["site_id"]))
        levels = [x for x in q.get("level", "").split(",") if x in ("critical", "warning", "info", "ok")]
        if levels:
            where.append("e.level IN (%s)" % ",".join("?" * len(levels)))
            a += levels
        if q.get("q"):
            where.append("(e.message LIKE ? OR e.code LIKE ? OR c.name LIKE ?)")
            a += ["%" + q["q"][:80] + "%"] * 3
        try:
            if q.get("since"):
                where.append("e.ts>=?")
                a.append(float(q["since"]))
            lim = min(max(int(q.get("limit", 100)), 1), 500)
            off = max(int(q.get("offset", 0)), 0)
        except ValueError:
            raise HttpError(400, "Bad filter values.")
        sev = "CASE e.level WHEN 'critical' THEN 3 WHEN 'warning' THEN 2 WHEN 'info' THEN 1 ELSE 0 END"
        order = "ASC" if q.get("order") == "asc" else "DESC"
        by = (sev + " " + order + ", e.ts DESC") if q.get("sort") == "severity" else ("e.ts " + order)
        base = ("FROM events e JOIN cabinets c ON c.id=e.cabinet_id JOIN sites s ON s.id=c.site_id WHERE " + " AND ".join(where))
        rows = self.db.q("SELECT e.id, e.ts, e.level, e.code, e.message, e.cabinet_id, c.name AS cabinet, c.site_id, s.name AS site, "
                         "(SELECT n.id FROM snapshots n WHERE n.cabinet_id=e.cabinet_id AND (n.device_event_id=e.device_event_id "
                         " OR (e.snapshot!='' AND n.name=e.snapshot)) LIMIT 1) AS snapshot_id " + base +
                         " ORDER BY " + by + " LIMIT ? OFFSET ?", a + [lim, off])
        counts = {r["level"]: r["n"] for r in self.db.q("SELECT e.level, COUNT(*) n " + base + " GROUP BY e.level", a)}
        return {"events": [dict(r) for r in rows], "counts": counts, "total": sum(counts.values()), "limit": lim, "offset": off}

    def live_picture_get(self, ctx, d):
        c = self.cab(ctx, ctx["args"][0])
        need(ingest.effective_config(self.db, c)["live_picture"]["enabled"], "The live picture is switched off.", 404)
        path = live.picture_path(self.data_dir, c["org_id"], c["id"])
        need(os.path.isfile(path), "No picture yet.", 404)
        with open(path, "rb") as f:
            data = f.read()
        return 200, {"Content-Type": "image/jpeg", "X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=60",
                     "Content-Security-Policy": "default-src 'none'"}, data

    # live feed
    def _live_rows(self, ctx):
        q = ("SELECT c.*, cs.last_report_at, cs.last_contact, cs.status, cs.detail, cs.door, cs.temp, cs.humidity, cs.cpu_temp, "
             "cs.wifi, cs.pads_days, cs.battery_days, cs.audio_listening FROM cabinets c "
             "LEFT JOIN cabinet_state cs ON cs.cabinet_id=c.id WHERE c.org_id=?")
        a = [ctx["user"]["org_id"]]
        if ctx["query"].get("site_id"):
            q += " AND c.site_id=?"
            a.append(int(ctx["query"]["site_id"]))
        if ctx["query"].get("cabinet_id"):
            q += " AND c.id=?"
            a.append(int(ctx["query"]["cabinet_id"]))
        return self.db.q(q + " ORDER BY c.site_id, c.name LIMIT 500", a)

    def live_lease(self, ctx, d):
        qy = {}
        if d.get("site_id"):
            qy["site_id"] = d["site_id"]
        if d.get("cabinet_id"):
            qy["cabinet_id"] = d["cabinet_id"]
        rows = self._live_rows({**ctx, "query": qy})
        ids = [r["id"] for r in rows]
        if isinstance(d.get("cabinets"), list):
            want = {int(i) for i in d["cabinets"]}
            ids = [i for i in ids if i in want]
        until = live.request_lease(self.db, ctx["user"]["org_id"], ids, ctx["user"]["id"], ctx["now"])
        return {"until": until, "seconds": live.LEASE_SECONDS, "cabinets": ids}

    def live_feed(self, ctx, d):
        now = ctx["now"]
        out = []
        for c in self._live_rows(ctx):
            site = self.db.one("SELECT name FROM sites WHERE id=?", (c["site_id"],))
            pic = ingest.effective_config(self.db, c)["live_picture"]["enabled"]
            blk = live.feed(self.db, c, self.conn_state(c, now), c, now, self.data_dir, pic)
            blk["site"] = site["name"] if site else ""
            blk["location"] = c["location"]
            out.append(blk)
        return {"now": now, "lease_seconds": live.LEASE_SECONDS, "push_interval": live.PUSH_INTERVAL, "cabinets": out}

    # ------------------------------------------------------------ device endpoints
    def dev_enroll(self, ctx, d):
        ip, now = ctx["ip"], ctx["now"]
        fails = [t for t in self.enroll_fail.get(ip, []) if now - t < 600]
        need(len(fails) < 10, "Too many attempts. Wait 10 minutes.", 429)
        tok = self.db.one("SELECT * FROM enrollment_tokens WHERE token_hash=? AND used_at IS NULL AND expires_at>?",
                          (security.sha(str(d.get("token", ""))), now))
        if tok is None:
            self.enroll_fail[ip] = fails + [now]
            raise HttpError(403, "Enrollment code is wrong, used or expired.")
        key, key_hash, prefix = security.new_device_key()
        with self.db.tx() as c:
            c.execute("UPDATE devices SET revoked_at=? WHERE cabinet_id=? AND revoked_at IS NULL", (now, tok["cabinet_id"]))
            c.execute("INSERT INTO devices(org_id,cabinet_id,key_hash,key_prefix,enrolled_at,fw_version,hw_info,last_ip) "
                      "VALUES(?,?,?,?,?,?,?,?)", (tok["org_id"], tok["cabinet_id"], key_hash, prefix, now,
                                                  str(d.get("fw_version", ""))[:32], str(d.get("hw_info", ""))[:120], ip))
            c.execute("UPDATE enrollment_tokens SET used_at=? WHERE id=?", (now, tok["id"]))
        audit(self.db, tok["org_id"], "device", "device.enroll", "cabinet", tok["cabinet_id"], ip=ip, now=now)
        cab = self.db.one("SELECT * FROM cabinets WHERE id=?", (tok["cabinet_id"],))
        cfg = ingest.effective_config(self.db, cab)
        return {"device_key": key, "cabinet": cab["name"], "report_minutes": cfg["report_minutes"], "server_time": now}

    def dev_reports(self, ctx, d):
        return ingest.ingest_batch(self.db, ctx["device"], ctx["cab"], d, ctx["ip"], ctx["now"])

    def dev_poll(self, ctx, d):
        seen = d.get("config_version") if isinstance(d.get("config_version"), int) else None
        ingest.touch_contact(self.db, ctx["device"], ctx["cab"], seen, ctx["ip"],
                             d.get("sent_at") if isinstance(d.get("sent_at"), (int, float)) else None, ctx["now"])
        for c in [c for c in (d.get("command_results") or []) if isinstance(c, dict) and isinstance(c.get("id"), int)][:50]:
            self.db.run("UPDATE commands SET state=?, finished_at=?, result=? WHERE id=? AND cabinet_id=? "
                        "AND state IN('pending','delivered')", ("done" if c.get("ok") else "failed", ctx["now"],
                                                               str(c.get("result", ""))[:300], c["id"], ctx["cab"]["id"]))
        return ingest.device_response(self.db, ctx["cab"], seen, ctx["now"])

    def dev_clip(self, ctx, d):
        q, cab = ctx["query"], ctx["cab"]
        need(len(ctx["raw"]) <= CLIP_LIMIT, "Clip too large.", 413)
        need(ingest.ID_RE.match(q.get("clip_id", "")), "clip_id missing or malformed.")
        need(ctx["raw"][:4] == b"PK\x03\x04", "A zip file is required.")
        if self.db.one("SELECT 1 FROM clips WHERE cabinet_id=? AND clip_id=?", (cab["id"], q["clip_id"])):
            return {"ok": True, "duplicate": True}
        try:
            started = float(q.get("started_at", ctx["now"]))
            dur = float(q.get("duration", 0))
            frames = int(q.get("frames", 0))
        except ValueError:
            raise HttpError(400, "Bad clip numbers.")
        folder = os.path.join(self.data_dir, "clips", str(cab["org_id"]), str(cab["id"]))
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, q["clip_id"] + ".zip")
        with open(path, "wb") as f:
            f.write(ctx["raw"])
        self.db.run("INSERT INTO clips(org_id,cabinet_id,clip_id,reason,started_at,duration,frames,size,path,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)", (cab["org_id"], cab["id"], q["clip_id"], q.get("reason", "")[:32],
                                                    started, dur, frames, len(ctx["raw"]), path, ctx["now"]))
        return {"ok": True}

    def dev_live(self, ctx, d):
        """The Pi's pushed sensor snapshot. Stored only while someone holds a lease on this cabinet."""
        cab = ctx["cab"]
        data = live.validate(d)
        need(data is not None, "A sensor snapshot is required.")
        ingest.touch_contact(self.db, ctx["device"], cab, None, ctx["ip"], None, ctx["now"])
        info = live.lease_info(self.db, cab["id"], ctx["now"])
        if info["active"]:
            live.store(self.db, cab, data, ctx["now"])
        return {"ok": True, "stored": info["active"], "live": info, "server_time": ctx["now"],
                "camera": live.camera_info_for_device(self.db, cab["id"], ctx["now"])}

    def dev_snapshot(self, ctx, d):
        q, cab, raw = ctx["query"], ctx["cab"], ctx["raw"]
        need(0 < len(raw) <= SNAP_LIMIT, "Picture too large.", 413)
        need(SNAP_NAME_RE.match(q.get("name", "")), "name missing or malformed.")
        need(raw[:3] == b"\xff\xd8\xff", "A JPEG picture is required.")
        if self.db.one("SELECT 1 FROM snapshots WHERE cabinet_id=? AND name=?", (cab["id"], q["name"])):
            return {"ok": True, "duplicate": True}
        try:
            ts = float(q.get("ts", ctx["now"]))
            eid = int(q["event_id"]) if q.get("event_id") else None
        except ValueError:
            raise HttpError(400, "Bad ts or event_id.")
        need(1e9 <= ts <= ctx["now"] + 900, "ts is out of range.")
        folder = os.path.join(self.data_dir, "snapshots", str(cab["org_id"]), str(cab["id"]))
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, q["name"])
        with open(path, "wb") as f:
            f.write(raw)
        self.db.run("INSERT INTO snapshots(org_id,cabinet_id,name,ts,tag,device_event_id,size,path,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?)", (cab["org_id"], cab["id"], q["name"], ts, q.get("tag", "")[:32], eid,
                                                 len(raw), path, ctx["now"]))
        cap = org_settings(self.db, cab["org_id"]).get("max_snapshots_per_cabinet") or 0
        if cap:
            for r in self.db.q("SELECT id,path FROM snapshots WHERE cabinet_id=? ORDER BY ts DESC LIMIT -1 OFFSET ?", (cab["id"], cap)):
                self.db.run("DELETE FROM snapshots WHERE id=?", (r["id"],))
                self._rm(r["path"])
        return {"ok": True}

    def dev_live_picture(self, ctx, d):
        """One still for the Live page. Kept only as the latest file per cabinet; refused unless the setting is on and a lease exists."""
        cab, raw = ctx["cab"], ctx["raw"]
        need(0 < len(raw) <= live.PICTURE_MAX, "Picture too large.", 413)
        need(raw[:3] == b"\xff\xd8\xff", "A JPEG picture is required.")
        on = ingest.effective_config(self.db, cab)["live_picture"]["enabled"]
        info = live.lease_info(self.db, cab["id"], ctx["now"])
        watching = live.camera_active(self.db, cab["id"], ctx["now"])     # only while someone runs "View Live Camera"
        if on and watching:
            live.camera_picture_arrived(self.db, cab["id"], ctx["now"])
            path = live.picture_path(self.data_dir, cab["org_id"], cab["id"])
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "wb") as f:
                f.write(raw)
            os.replace(path + ".tmp", path)
        return {"ok": True, "stored": bool(on and watching), "live": info,
                "camera": live.camera_info_for_device(self.db, cab["id"], ctx["now"])}
