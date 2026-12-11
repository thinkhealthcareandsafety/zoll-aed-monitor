"""Pi side of the central platform (standard library only).

What it does, once enabled in aedmon_config.json ("central"):
  * every report_minutes (default 30, on the wall clock) it sends one report: AED status, readings, beeps, events
  * the microphone listener and the status-light detector in aedmon.py are NOT touched: they run all the time
  * it records short evidence clips (JPEG frames in a zip) from the live camera picture: every 30 minutes for
    2 minutes, and on triggers (beeps, loud noise, door opened, AED status becoming a problem); see capture_policy.py
  * the picture taken at each AED status change is uploaded too (single JPEGs; they show in the site gallery)
  * while someone watches the live page the platform says so in its answers; the agent then pushes a small
    sensor snapshot every few seconds (POST /api/v1/device/live) and stops again when the lease ends
  * urgent changes (status turns bad or recovers, door opens) are pushed at once, not at the next slot
  * everything goes through a disk buffer (data/central_outbox.db): offline Pis keep their reports and send them,
    oldest first, when the network is back; the server ignores duplicates, so retries are safe
  * it applies the configuration the platform sends and runs the few allowed commands

Enrol a Pi once:  python3 aedmon.py --enroll https://central.example.com --token aede_...
"""
import io
import json
import logging
import os
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile

import capture_policy as cp

log = logging.getLogger("aedmon.central")

MIN_VALID_CLOCK = 1_700_000_000        # before NTP has set the clock the Pi may think it is 1970
BATCH = 20
LIVE_PICTURE_MAX = 400_000               # bytes; a larger picture is not sent
LIVE_INTERVAL = 5                       # seconds between live pushes while someone watches
URGENT_GAP = 120                        # seconds between urgent pushes
MAX_OUTBOX_REPORTS = 3000               # about 60 days at 30 minutes; the oldest are dropped first
MAX_OUTBOX_CLIP_BYTES = 150_000_000
MAX_OUTBOX_SNAPS = 500                  # pictures waiting for the network (each is a reference to a file, not a copy)
LIVE_TIMEOUT = 6                        # seconds: a live push never waits long
SAFE_STATUS_OK = {"READY", "STARTING", "FINDING"}
LEVEL_BAD = {"warning", "critical"}

DEFAULT_REMOTE = {
    "report_minutes": 30, "urgent_push": {"enabled": True, "min_gap_seconds": URGENT_GAP, "door": True}, "command_poll_seconds": 0, "live_poll_seconds": 60,
    "capture": {"schedule": {"enabled": False, "interval_minutes": 30, "duration_seconds": 120, "offset_minutes": 0, "fps": 1.0},
                "triggers": {"beep": {"enabled": True, "min_beeps": 1, "window_seconds": 120, "clip_seconds": 30},
                             "loud_noise": {"enabled": False, "rms_threshold": 4000, "clip_seconds": 30},
                             "door_open": {"enabled": True, "clip_seconds": 30},
                             "status_problem": {"enabled": True, "clip_seconds": 30}},
                "cooldown_seconds": 300, "max_clips_per_day": 120, "fps": 1.0},
    "live_picture": {"enabled": False, "interval_seconds": 8},
    "monitor": {},                       # only settings the platform sets explicitly; local calibration is kept otherwise
}
# remote name -> (section, key) in aedmon_config.json; only these can be changed from the platform
MONITOR_MAP = {"audio_snr": ("audio", "snr"), "audio_min_rms": ("audio", "min_rms"),
               "audio_beeps_for_alert": ("audio", "beeps_for_alert"),
               "door_open_alert_minutes": ("door", "open_alert_minutes"),
               "climate_temp_high_warn": ("climate", "temp_high_warn"), "climate_temp_low_warn": ("climate", "temp_low_warn")}


class TransportError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


class Transport:
    """HTTPS to the platform with the device key. Plain http:// is refused except for localhost (bench tests)."""

    def __init__(self, url, key, timeout=25):
        self.url, self.key, self.timeout = url.rstrip("/"), key, timeout
        host = urllib.parse.urlsplit(self.url).hostname or ""
        if not self.url.startswith("https://") and host not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("central.url must start with https://")

    def post(self, path, obj=None, raw=None, ctype="application/zip", timeout=None):
        data = raw if raw is not None else json.dumps(obj).encode()
        req = urllib.request.Request(self.url + path, data, {
            "Content-Type": ctype if raw is not None else "application/json",
            "Authorization": "Bearer " + self.key, "User-Agent": "aedmon"})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return r.status, json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            try:
                body = json.loads(e.read().decode() or "{}")
            except ValueError:
                body = {}
            return e.code, body
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise TransportError(str(e))


class Outbox:
    """Reports and clips waiting to be uploaded. Survives power cuts (SQLite, WAL)."""

    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.lock = threading.Lock()
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, report_id TEXT UNIQUE, period_end REAL, body TEXT);
            CREATE TABLE IF NOT EXISTS clips(id INTEGER PRIMARY KEY, clip_id TEXT UNIQUE, path TEXT, size INTEGER, meta TEXT);
            CREATE TABLE IF NOT EXISTS snaps(id INTEGER PRIMARY KEY, name TEXT UNIQUE, path TEXT, meta TEXT);
        """)

    def _q(self, sql, a=(), fetch=False):
        with self.lock:
            cur = self.db.execute(sql, a)
            self.db.commit()
            return cur.fetchall() if fetch else cur.rowcount

    def put_report(self, rep):
        self._q("INSERT OR IGNORE INTO reports(report_id,period_end,body) VALUES(?,?,?)",
                (rep["report_id"], rep["period_end"], json.dumps(rep)))
        n = self._q("SELECT COUNT(*) FROM reports", fetch=True)[0][0]
        if n > MAX_OUTBOX_REPORTS:
            self._q("DELETE FROM reports WHERE id IN (SELECT id FROM reports ORDER BY id LIMIT ?)", (n - MAX_OUTBOX_REPORTS,))

    def reports(self, limit=BATCH):
        return [json.loads(r[0]) for r in self._q("SELECT body FROM reports ORDER BY period_end, id LIMIT ?", (limit,), True)]

    def drop_reports(self, ids):
        for i in ids:
            self._q("DELETE FROM reports WHERE report_id=?", (i,))

    def count_reports(self):
        return self._q("SELECT COUNT(*) FROM reports", fetch=True)[0][0]

    def put_snap(self, name, path, meta):
        self._q("INSERT OR IGNORE INTO snaps(name,path,meta) VALUES(?,?,?)", (name, path, json.dumps(meta)))
        n = self._q("SELECT COUNT(*) FROM snaps", fetch=True)[0][0]
        if n > MAX_OUTBOX_SNAPS:
            self._q("DELETE FROM snaps WHERE id IN (SELECT id FROM snaps ORDER BY id LIMIT ?)", (n - MAX_OUTBOX_SNAPS,))

    def next_snap(self):
        r = self._q("SELECT name,path,meta FROM snaps ORDER BY id LIMIT 1", fetch=True)
        return (r[0][0], r[0][1], json.loads(r[0][2])) if r else None

    def drop_snap(self, name):
        self._q("DELETE FROM snaps WHERE name=?", (name,))

    def count_snaps(self):
        return self._q("SELECT COUNT(*) FROM snaps", fetch=True)[0][0]

    def put_clip(self, clip_id, path, meta):
        self._q("INSERT OR IGNORE INTO clips(clip_id,path,size,meta) VALUES(?,?,?,?)",
                (clip_id, path, os.path.getsize(path), json.dumps(meta)))
        while True:                                  # keep the disk bounded: oldest clips go first
            rows = self._q("SELECT id,path,size FROM clips ORDER BY id", fetch=True)
            if sum(r[2] for r in rows) <= MAX_OUTBOX_CLIP_BYTES or len(rows) <= 1:
                break
            self.drop_clip(rows[0][1])

    def next_clip(self):
        r = self._q("SELECT clip_id,path,meta FROM clips ORDER BY id LIMIT 1", fetch=True)
        return (r[0][0], r[0][1], json.loads(r[0][2])) if r else None

    def drop_clip(self, path):
        self._q("DELETE FROM clips WHERE path=?", (path,))
        try:
            os.remove(path)
        except OSError:
            pass

    def count_clips(self):
        return self._q("SELECT COUNT(*) FROM clips", fetch=True)[0][0]


def _merge(base, over):
    out = json.loads(json.dumps(base))
    for k, v in (over or {}).items():
        if k == "monitor" and isinstance(v, dict):
            out[k] = dict(v)
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif k in out:
            out[k] = v
    return out


class CentralAgent:
    def __init__(self, mon, transport=None, clock=time.time, mono=time.monotonic, state_dir=None, version=""):
        self.mon, self.clock, self.mono, self.version = mon, clock, mono, version
        c = mon.cfg.get("central", {})
        self.transport_factory = Transport
        self.transport = transport or Transport(c["url"], c["apikey"])
        self.dir = state_dir or mon.data_dir
        os.makedirs(os.path.join(self.dir, "central_clips"), exist_ok=True)
        self.outbox = Outbox(os.path.join(self.dir, "central_outbox.db"))
        self.state_path = os.path.join(self.dir, "central_state.json")
        self.state_lock = threading.Lock()
        self.state = {"cursor": 0.0, "event_id": 0, "slot": -1, "config": DEFAULT_REMOTE, "config_version": 0}
        try:
            with open(self.state_path) as f:
                self.state.update(json.load(f))
        except (OSError, ValueError):
            pass
        self.cfg = _merge(DEFAULT_REMOTE, self.state["config"])
        self.gate = cp.TriggerGate(self.cfg["capture"])
        self.watch = cp.TriggerWatcher()
        self.offset = 0.0                       # server time minus our clock, learnt from answers
        self.fail, self.retry_at, self.last_ok = 0, 0.0, 0.0
        self.sync_requested = False
        self.results = list(self.state.pop("pending_results", []))   # command results waiting to go back (kept over a restart)
        self.learn_thread, self.learn_stop = None, threading.Event()
        old = self.state.pop("learn", None)       # beep learning cut off by a restart: say so, and clean up
        if old:
            self.results.append({"id": old.get("id"), "ok": False,
                                 "result": "stopped by a restart of the cabinet; nothing was changed. Send it again."})
            try:
                os.remove(old.get("file", ""))
            except OSError:
                pass
        self.rec = None                         # (thread, until, reason)
        self.rec_lock = threading.Lock()
        self.last_urgent, self.prev_status, self.prev_door, self.urgent_pending = -1e9, None, None, False
        self.last_poll = 0.0
        self.last_pic, self.camera_until, self.camera_interval = 0.0, 0.0, 2
        self.live_until, self.last_live, self.idle_poll = 0.0, 0.0, None      # live lease (monotonic), last push, server-set idle poll
        self.jitter = int(uuid.uuid5(uuid.NAMESPACE_URL, c.get("apikey", "") or "x").int % 90)   # spreads the fleet

    # ---------------------------------------------------------------- time
    def now(self):
        return self.clock() + self.offset

    def clock_ok(self):
        return self.clock() > MIN_VALID_CLOCK

    def save_state(self):
        with self.state_lock:                     # the beep learning thread saves too
            tmp = self.state_path + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.state, f)
            os.replace(tmp, self.state_path)

    # ---------------------------------------------------------------- reports
    def slot(self, now):
        step = self.cfg["report_minutes"] * 60
        return int((now - self.jitter) // step)

    def report_due(self, now):
        return self.slot(now) > self.state["slot"]

    def _rows(self, sql, a=()):
        return self.mon.store._run(sql, a, fetch=True) or []

    def build_report(self, now, urgent=False):
        m, st = self.mon, self.state
        start = st["cursor"] or now - self.cfg["report_minutes"] * 60
        mins = self._rows("SELECT status FROM minutes WHERE ts>=? AND ts<?", (start, now))
        ready = (sum(1 for r in mins if r[0] == "READY") / len(mins)) if mins else None
        cl = self._rows("SELECT AVG(t_avg),MIN(t_min),MAX(t_max),AVG(h_avg),MAX(h_max) FROM climate WHERE ts>=? AND ts<?", (start, now))
        cl = cl[0] if cl and cl[0][0] is not None else (None,) * 5
        sy = self._rows("SELECT MAX(temp),AVG(mon_cpu),AVG(mem),AVG(wifi) FROM sysmin WHERE ts>=? AND ts<?", (start, now))
        sy = sy[0] if sy else (None,) * 4
        beeps = self._rows("SELECT COUNT(*) FROM beeplog WHERE ts>=? AND ts<?", (start, now))[0][0]
        evs = self._rows("SELECT id,ts,level,status,message,snapshot FROM events WHERE id>? ORDER BY id LIMIT 200", (st["event_id"],))
        site = m.cfg.get("site", {})
        door = (getattr(m, "door", {}) or {}).get("state")
        rnd = lambda v, n=1: None if v is None else round(v, n)
        rep = {
            "report_id": "r-%d-%s" % (int(now), uuid.uuid4().hex[:8]),
            "period_start": start, "period_end": now, "sent_at": now, "urgent": urgent, "fw_version": self.version,
            "config_version": st["config_version"], "status": m.status, "detail": (m.detail or "")[:300],
            "ready_share": rnd(ready, 3), "door": door if door in ("open", "closed") else None,
            "climate": {"t_avg": rnd(cl[0]), "t_min": rnd(cl[1]), "t_max": rnd(cl[2]), "h_avg": rnd(cl[3]), "h_max": rnd(cl[4])},
            "system": {"cpu_temp": rnd(sy[0]), "cpu": rnd(sy[1]), "mem": rnd(sy[2]), "wifi": rnd(sy[3])},
            "audio": {"listening": bool(m.cfg.get("audio", {}).get("enabled")), "beeps": beeps, "rms": rnd(getattr(m, "audio_rms", None))},
            "expiry": {"pads": site.get("pads_expiry", ""), "battery": site.get("battery_expiry", "")},
            "events": [{"id": e[0], "ts": e[1], "level": e[2], "code": (e[3] or "")[:32], "message": e[4] or "",
                        "snapshot": os.path.basename(e[5]) if e[5] else ""} for e in evs],
            "command_results": list(self.results),
        }
        del self.results[:len(rep["command_results"])]   # they travel inside this report (which is buffered on disk)
        self.queue_snapshots(evs)
        if evs:
            st["event_id"] = evs[-1][0]
        st["cursor"] = now
        return rep

    def queue_snapshots(self, evs):
        """The picture of each status-change event is uploaded as a single JPEG (never video)."""
        folder = getattr(self.mon, "snap_dir", None)
        for e in evs:
            name = os.path.basename(e[5]) if len(e) > 5 and e[5] else ""
            path = os.path.join(folder, name) if folder and name else ""
            if path and os.path.isfile(path):
                self.outbox.put_snap(name, path, {"ts": e[1], "event_id": e[0], "tag": (e[3] or "")[:32]})

    def build_live(self):
        """A small snapshot of every sensor, in the field names of the Pi's own GET /api/state."""
        m = self.mon
        try:
            s = m.state() if hasattr(m, "state") else None
        except Exception:
            log.exception("central live: state")
            s = None
        if not s:
            door = (getattr(m, "door", {}) or {}).get("state")
            return {"status": m.status, "detail": (m.detail or "")[:300], "audio": {"enabled": True, "rms": getattr(m, "audio_rms", None),
                                                                                  "beeps": len(getattr(m, "beeps", []))},
                    "door": {"enabled": True, "state": door}}
        ex = s.get("expiry") or {}
        return {"status": s.get("status"), "detail": s.get("detail"), "since": s.get("since"), "period": s.get("period"),
                "last_flash": s.get("last_flash"), "camera": {"fps": s.get("fps"), "frame_age": s.get("frame_age")},
                "audio": {k: (s.get("audio") or {}).get(k) for k in ("enabled", "rms", "beeps")},
                "door": {k: (s.get("door") or {}).get(k) for k in ("enabled", "state", "open_for")},
                "climate": {k: (s.get("climate") or {}).get(k) for k in ("enabled", "t", "h", "dew", "error")},
                "call": {k: (s.get("call") or {}).get(k) for k in ("enabled", "state", "contacts")},
                "expiry": {"pads_days": (ex.get("pads") or {}).get("days"), "battery_days": (ex.get("battery") or {}).get("days")},
                "sys": {k: (s.get("sys") or {}).get(k) for k in ("cpu", "temp", "mem", "wifi_dbm")}}

    def live_active(self):
        return self.mono() < self.live_until

    def live_step(self):
        """While a lease is active push a sensor snapshot every few seconds. Short timeout; errors only end the push."""
        if not self.live_active() or self.mono() - self.last_live < LIVE_INTERVAL:
            return
        self.last_live = self.mono()
        try:
            code, resp = self.transport.post("/api/v1/device/live", self.build_live(), timeout=LIVE_TIMEOUT)
        except TransportError:
            return
        except TypeError:                                  # a transport without the timeout argument (tests)
            code, resp = self.transport.post("/api/v1/device/live", self.build_live())
        if code == 200:
            self._lease(resp.get("live"))
            self._camera(resp.get("camera"))
        elif code in (401, 403):
            self.live_until = 0.0

    def _camera(self, info):
        """The platform says whether someone is running "View Live Camera" on this cabinet right now."""
        if isinstance(info, dict):
            self.camera_until = self.mono() + 10 if info.get("active") else 0.0
            self.camera_interval = max(1, min(int(info.get("interval", 2)), 30))

    def picture_step(self):
        """While a camera view runs (and the platform setting allows it), send one still every couple of seconds.
        The view ends by itself on the platform after 30 seconds; nothing is stored on the Pi."""
        if not self.cfg.get("live_picture", {}).get("enabled") or self.mono() >= self.camera_until:
            return
        if self.mono() - self.last_pic < self.camera_interval:
            return
        self.last_pic = self.mono()
        jpg = self.mon.current_jpeg()
        if not jpg or len(jpg) > LIVE_PICTURE_MAX:
            return
        try:
            code, resp = self.transport.post("/api/v1/device/live-picture", raw=jpg, ctype="image/jpeg", timeout=LIVE_TIMEOUT)
        except (TransportError, TypeError):
            return
        if code == 200:
            self._camera(resp.get("camera"))

    def _lease(self, info):
        if isinstance(info, dict) and info.get("active"):
            self.live_until = self.mono() + min(int(info.get("seconds", 0)), 300)
        else:
            self.live_until = 0.0

    def enqueue_report(self, now, urgent=False):
        rep = self.build_report(now, urgent)
        self.outbox.put_report(rep)            # first on disk ...
        self.save_state()                      # ... then the cursor moves, so a crash cannot lose a period
        return rep

    # ---------------------------------------------------------------- upload
    def flush(self, now):
        """Send what is waiting, oldest first. Returns True when the outbox is empty afterwards."""
        if self.mono() < self.retry_at:
            return False
        try:
            while True:
                batch = self.outbox.reports(BATCH)
                if not batch:
                    break
                for r in batch:
                    r["sent_at"] = self.now()
                    r["buffered"] = r["period_end"] < self.now() - 900 and not r.get("urgent")
                code, resp = self.transport.post("/api/v1/device/reports", {"reports": batch})
                if code in (401, 403):
                    log.error("central: the platform refused our key (%s). Enrol again.", resp.get("error"))
                    return self._backoff(fixed=3600)
                if code >= 400 and code != 400:
                    return self._backoff()
                if code == 400:                  # the whole batch is malformed: drop it so we do not loop forever
                    log.error("central: batch rejected: %s", resp.get("error"))
                    self.outbox.drop_reports([r["report_id"] for r in batch])
                    continue
                self._ok(resp)
                done = [x["report_id"] for x in resp.get("results", []) if x.get("status") in ("stored", "duplicate", "rejected")]
                for x in resp.get("results", []):
                    if x.get("status") == "rejected":
                        log.warning("central: report %s rejected: %s", x.get("report_id"), x.get("error"))
                self.outbox.drop_reports(done)
                if not done:
                    return self._backoff()
            while True:
                snap = self.outbox.next_snap()
                if not snap:
                    break
                name, path, meta = snap
                try:
                    with open(path, "rb") as f:
                        data = f.read()
                except OSError:
                    self.outbox.drop_snap(name)
                    continue
                q = urllib.parse.urlencode({"name": name, "ts": meta["ts"], "event_id": meta["event_id"], "tag": meta["tag"]})
                code, resp = self.transport.post("/api/v1/device/snapshots?" + q, raw=data, ctype="image/jpeg")
                if code == 200 or code in (400, 413):
                    self.outbox.drop_snap(name)
                else:
                    return self._backoff()
            while True:
                clip = self.outbox.next_clip()
                if not clip:
                    break
                cid, path, meta = clip
                try:
                    with open(path, "rb") as f:
                        data = f.read()
                except OSError:
                    self.outbox.drop_clip(path)
                    continue
                q = urllib.parse.urlencode({"clip_id": cid, "reason": meta["reason"], "started_at": meta["started_at"],
                                            "duration": meta["duration"], "frames": meta["frames"]})
                code, resp = self.transport.post("/api/v1/device/clips?" + q, raw=data)
                if code == 200:
                    self.outbox.drop_clip(path)
                elif code in (400, 413):
                    log.warning("central: clip %s refused: %s", cid, resp.get("error"))
                    self.outbox.drop_clip(path)
                else:
                    return self._backoff()
            return True
        except TransportError as e:
            log.info("central: offline (%s); %d reports and %d clips are waiting", e, self.outbox.count_reports(), self.outbox.count_clips())
            return self._backoff()

    def _backoff(self, cap=600, fixed=None):
        self.fail += 1
        self.retry_at = self.mono() + (fixed or min(cap, 20 * 2 ** min(self.fail, 6)))
        return False

    def _ok(self, resp):
        self.fail, self.retry_at, self.last_ok = 0, 0.0, self.mono()
        if "server_time" in resp:
            self.offset = resp["server_time"] - self.clock() if abs(resp["server_time"] - self.clock()) > 120 else 0.0
        self._lease(resp.get("live"))
        self._camera(resp.get("camera"))
        if isinstance(resp.get("poll_seconds"), int):
            self.idle_poll = resp["poll_seconds"]
        if "config" in resp:
            self.apply_config(resp["config"], resp.get("config_version", 0))
        for cmd in resp.get("commands", []):
            self.run_command(cmd)

    def poll(self):
        sent = list(self.results)                 # results added meanwhile (beep learning thread) wait for the next poll
        try:
            code, resp = self.transport.post("/api/v1/device/poll", {"config_version": self.state["config_version"],
                                                                     "sent_at": self.now(), "command_results": sent})
        except TransportError:
            return
        if code == 200:
            del self.results[:len(sent)]
            self._ok(resp)

    # ---------------------------------------------------------------- configuration and commands
    def apply_config(self, cfg, version):
        old_minutes = self.cfg["report_minutes"]
        self.cfg = _merge(DEFAULT_REMOTE, cfg)
        if self.cfg["report_minutes"] != old_minutes:     # slot numbers of different lengths are not comparable
            self.state["slot"] = self.slot(self.now())
        self.gate = cp.TriggerGate(self.cfg["capture"])
        self.state["config"], self.state["config_version"] = self.cfg, version
        self.save_state()
        want = {}
        for k, (sec, key) in MONITOR_MAP.items():
            if k in self.cfg["monitor"] and self.mon.cfg.get(sec, {}).get(key) != self.cfg["monitor"][k]:
                want.setdefault(sec, {})[key] = self.cfg["monitor"][k]
        if want:
            self.mon.update_config(want)
        log.info("central: configuration version %s applied", version)

    restart_delay = 3
    restart_timer = None

    def _restart_after(self):
        """Keep the results on disk, then restart: they are sent at the first contact after the restart."""
        def go():
            self.state["pending_results"] = list(self.results)
            self.save_state()
            self.mon.restart()
        self.restart_timer = threading.Timer(self.restart_delay, go)
        self.restart_timer.daemon = True
        self.restart_timer.start()

    def _change_server(self, cmd):
        """Move this cabinet to another AED Central (same database copied there, so the same key works).
        The new server is tried first; only if it accepts this cabinet's key is the address changed.
        The answer goes to the old server (where the command came from) before the switch."""
        url = str((cmd.get("args") or {}).get("url", "")).strip().rstrip("/")
        new = self.transport_factory(url, self.mon.cfg["central"]["apikey"])     # refuses anything but https://
        if url == self.transport.url:
            return "already reporting to " + url
        try:
            code, _ = new.post("/api/v1/device/poll", {"config_version": self.state["config_version"], "sent_at": self.now(),
                                                       "command_results": []})
        except TransportError as e:
            raise RuntimeError("could not reach the new server: %s" % e)
        if code != 200:
            raise RuntimeError("the new server did not accept this cabinet (HTTP %s); is the database copied there?" % code)
        msg = "now reporting to " + url
        try:                                           # tell the old server before leaving it
            self.transport.post("/api/v1/device/poll", {"config_version": self.state["config_version"], "sent_at": self.now(),
                                                        "command_results": [{"id": cmd.get("id"), "ok": True, "result": msg}]})
        except TransportError:
            pass
        self.mon.update_config({"central": {"url": url}})
        self.transport = new
        self.answered_elsewhere = True                 # the answer already went to the old server
        log.info("central: moved to %s", url)
        return msg

    def run_command(self, cmd):
        t, ok, msg = cmd.get("type"), True, "ok"
        cid = cmd.get("id")
        done = self.state.setdefault("done_commands", [])
        if cid is not None and self.learning() and self.state.get("learn", {}).get("id") == cid:
            return                                    # still listening: the answer comes when it is finished
        if cid is not None and cid in done:          # already carried out (for example before a restart): only answer again
            self.results.append({"id": cid, "ok": True, "result": "already done"})
            return
        if cid is not None:                           # remember first, so a restart can never repeat it
            done.append(cid)
            del done[:-100]
            self.save_state()
        restart = False
        try:
            if t == "sync_now":
                self.sync_requested = True
            elif t == "take_snapshot":
                path = self.mon.save_snapshot("remote")
                ok, msg = bool(path), os.path.basename(path) if path else "no camera picture"
                if path:
                    self.start_recording("snapshot", 1, 1.0)
            elif t == "record_clip":
                self.start_recording("manual", int(cmd.get("args", {}).get("seconds", 30)), self.cfg["capture"]["fps"])
            elif t == "send_test_alert":
                self.mon.alerter.notice("central-test", "info", "Test alert", "Sent from the central platform.", cooldown=0)
            elif t == "restart_monitor":
                restart = True
                msg = "restarting in 3 s"
            elif t == "update_software":
                up = self.mon.updater
                done_to = up.apply()
                if done_to is None:
                    msg = "already the newest version (%s)" % self.version
                else:
                    msg = "updated to %s; restarting (goes back by itself if it does not start)" % done_to
                    restart = True
            elif t == "change_server":
                msg = self._change_server(cmd)
            elif t == "learn_beep":
                msg = self._learn_start(cmd)
                if msg is None:                       # started: the answer is sent when it is finished
                    return
                ok = False
            elif t == "rollback_software":
                msg = "back to %s; restarting" % self.mon.updater.undo()
                restart = True
            else:
                ok, msg = False, "unknown command"
        except Exception as e:
            log.exception("central command %s", t)
            ok, msg = False, str(e)[:200]
            restart = False
        if not getattr(self, "answered_elsewhere", False):
            self.results.append({"id": cmd.get("id"), "ok": ok, "result": msg})
        self.answered_elsewhere = False
        if restart:                                   # only after the result is recorded, so it survives the restart
            self._restart_after()

    # ---------------------------------------------------------------- learning the AED beep
    LEARN_ARGS = {"minutes": (30, 240, 120), "chirps": (2, 20, 6), "burst_seconds": (2, 120, 60),
                  "interval_minutes": (5, 240, 30)}
    learn_tick = 1.0                                  # seconds between checks while listening (tests make it short)
    learn_scale = 60.0                                # seconds per "minute" (tests make it short)

    def learning(self):
        return self.learn_thread is not None and self.learn_thread.is_alive()

    def _learn_start(self, cmd):
        """Start listening in the background. Returns None when started, else the reason it was not."""
        if self.learning():
            left = max(0, self.state.get("learn", {}).get("until", 0) - self.clock())
            return "already listening (%d min left)" % (left // 60 + 1)
        a, args = cmd.get("args") or {}, {}
        for k, (lo, hi, dflt) in self.LEARN_ARGS.items():
            v = a.get(k, dflt)
            args[k] = max(lo, min(hi, v)) if isinstance(v, (int, float)) and not isinstance(v, bool) else dflt
        path = os.path.join(self.dir, "beeplearn_%s.raw" % cmd.get("id"))
        seconds = args["minutes"] * self.learn_scale
        self.state["learn"] = {"id": cmd.get("id"), "until": self.clock() + seconds, "file": path}
        self.save_state()
        self.learn_stop.clear()
        self.learn_thread = threading.Thread(target=self._learn, args=(cmd.get("id"), path, seconds, args),
                                             name="beeplearn", daemon=True)
        self.learn_thread.start()
        log.info("central: learning the AED beep for %d min", args["minutes"])
        return None

    def _learn_record(self, path, seconds):
        a = self.mon.cfg.get("audio", {})
        end = time.monotonic() + seconds
        with open(path, "wb") as f:
            if a.get("enabled"):                      # the monitor owns the microphone: copy its sound
                self.mon.audio_tap = f
                try:
                    while time.monotonic() < end and not self.learn_stop.is_set():
                        self.learn_stop.wait(self.learn_tick)
                finally:
                    self.mon.audio_tap = None
            else:                                     # beep detection is off: the microphone is free
                proc = subprocess.Popen(["arecord", "-q", "-D", a.get("device", "default"), "-f", "S16_LE", "-r", "8000",
                                         "-c", "1", "-t", "raw", "-d", str(max(1, int(seconds)))],
                                        stdout=f, stderr=subprocess.DEVNULL)
                try:
                    proc.wait()
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def _learn_analyse(self, path, args):
        cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "beeplearn.py"), "--file", path,
               "--rate", "8000", "--chirps", str(args["chirps"]), "--burst-seconds", str(args["burst_seconds"]),
               "--interval-minutes", str(args["interval_minutes"]), "--json"]
        out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3600,
                             preexec_fn=lambda: os.nice(10)).stdout     # low priority: the monitor comes first
        return json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])

    def _learn(self, cid, path, seconds, args):
        ok, msg = False, "learning failed"
        try:
            self._learn_record(path, seconds)
            if not os.path.exists(path) or os.path.getsize(path) < 8000 * 2 * 10:
                raise RuntimeError("no sound from the microphone (is it connected?)")
            r = self._learn_analyse(path, args)
            msg = str(r.get("message") or "no answer from the analysis")
            if r.get("apply") and isinstance(r.get("settings"), dict):
                self.mon.update_config({"audio": r["settings"]})
                ok, msg = True, msg + " Applied."
                try:                                  # shows in the cabinet's event list too
                    self.mon.store.event("info", "BEEP_LEARNED", msg[:300])
                except Exception:
                    pass
        except Exception as e:
            log.exception("central: beep learning")
            msg = "learning failed: %s" % str(e)[:200]
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        self.results.append({"id": cid, "ok": ok, "result": msg[:300]})
        self.state.pop("learn", None)
        self.save_state()
        self.sync_requested = True                    # send the answer soon
        log.info("central: beep learning finished: %s", msg)

    # ---------------------------------------------------------------- evidence clips
    def start_recording(self, reason, seconds, fps):
        """Record `seconds` of the live picture. A recording already running is only extended."""
        until = self.mono() + seconds
        with self.rec_lock:
            if self.rec and self.rec[0].is_alive():
                self.rec[1][0] = max(self.rec[1][0], until)
                return False
            box = [until]
            th = threading.Thread(target=self._record, args=(reason, box, fps), daemon=True, name="central-rec")
            self.rec = (th, box, reason)
        th.start()
        return True

    def _record(self, reason, box, fps):
        clip_id = "c-%d-%s" % (int(self.now()), uuid.uuid4().hex[:6])
        path = os.path.join(self.dir, "central_clips", clip_id + ".zip")
        started, n, last = self.now(), 0, None
        try:
            with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
                while self.mono() < box[0]:
                    jpg = self.mon.current_jpeg()
                    if jpg and jpg is not last:
                        z.writestr("%04d.jpg" % n, jpg)
                        n += 1
                        last = jpg
                    time.sleep(max(0.05, 1.0 / max(0.2, fps)))
        except OSError as e:
            log.error("central: clip failed: %s", e)
            return
        if n == 0:
            os.remove(path)
            return
        self.outbox.put_clip(clip_id, path, {"reason": reason, "started_at": started, "duration": self.now() - started, "frames": n})

    def capture_step(self, now):
        cap = self.cfg["capture"]
        win = cp.schedule_window(now, cap["schedule"])
        if win and not (self.rec and self.rec[0].is_alive()):
            self.start_recording("schedule", max(1, win[1] - now), cap["schedule"]["fps"])
        m, tr = self.mon, cap["triggers"]
        bad = m.status not in SAFE_STATUS_OK
        conds = {
            "beep": cp.beep_trigger(list(m.beeps), self.mono(), tr["beep"]),
            "loud_noise": cp.loud_trigger(getattr(m, "audio_rms", None), tr["loud_noise"]),
            "door_open": tr["door_open"]["enabled"] and (getattr(m, "door", {}) or {}).get("state") == "open",
            "status_problem": tr["status_problem"]["enabled"] and bad,
        }
        for name, active in conds.items():
            if self.watch.rising(name, active) and self.gate.allow(now):
                self.start_recording(name, tr[name]["clip_seconds"], cap["fps"])

    # ---------------------------------------------------------------- main step
    def urgent_step(self, now):
        """True when the AED status or the door changed and the minimum gap since the last urgent push has passed.
        A change that arrives inside the gap is remembered and pushed as soon as the gap is over."""
        m = self.mon
        up = self.cfg["urgent_push"]
        door = (getattr(m, "door", {}) or {}).get("state") if up["door"] else None
        if self.prev_status is None:                       # first look: nothing to compare with
            self.prev_status, self.prev_door = m.status, door
            return False
        if (m.status, door) != (self.prev_status, self.prev_door):
            self.prev_status, self.prev_door = m.status, door
            self.urgent_pending = m.status not in ("STARTING", "FINDING") or self.urgent_pending
        if not up["enabled"]:                              # only the scheduled report carries changes
            self.urgent_pending = False
            return False
        if self.urgent_pending and now - self.last_urgent >= up["min_gap_seconds"]:
            self.urgent_pending, self.last_urgent = False, now
            return True
        return False

    def tick(self, now=None):
        """One scheduler step (called every few seconds). Safe to call from tests with a fake clock."""
        if not self.clock_ok():
            return
        now = now or self.now()
        try:
            self.capture_step(now)
        except Exception:
            log.exception("central capture")
        send = False
        urgent = self.urgent_step(now)
        if self.report_due(now):
            self.state["slot"] = self.slot(now)
            self.enqueue_report(now)
            send = True
        elif urgent or self.sync_requested:
            self.sync_requested = False
            self.enqueue_report(now, urgent=True)
            send = True
        if send or self.outbox.count_reports() or self.outbox.count_clips() or self.outbox.count_snaps():
            self.flush(now)
        try:
            self.live_step()
            self.picture_step()
        except Exception:
            log.exception("central live")
        idle = self.idle_poll if self.idle_poll is not None else self.cfg["live_poll_seconds"]
        polls = [p for p in (self.cfg["command_poll_seconds"], max(15, idle) if idle else 0) if p]
        poll = min(polls) if polls else 0
        if poll and self.mono() - self.last_poll >= poll and not send and not self.live_active() and self.mono() >= self.retry_at:
            self.last_poll = self.mono()
            self.poll()

    def start(self):
        def loop():
            while True:
                try:
                    self.tick()
                except Exception:
                    log.exception("central agent")
                time.sleep(1 if self.live_active() or self.mono() < self.camera_until else 5)
        threading.Thread(target=loop, name="central", daemon=True).start()


def enroll(url, token, cfg_path, version="", hw=""):
    """Exchange the one-time code for this Pi's own key and write it into the config file (mode 0600)."""
    url = url.rstrip("/")
    body = json.dumps({"token": token, "fw_version": version, "hw_info": hw}).encode()
    req = urllib.request.Request(url + "/api/v1/device/enroll", body, {"Content-Type": "application/json", "User-Agent": "aedmon"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            resp = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise SystemExit("Enrolment refused: %s" % json.loads(e.read().decode() or "{}").get("error", e.code))
    except (urllib.error.URLError, OSError) as e:
        raise SystemExit("Cannot reach %s: %s" % (url, e))
    cfg = {}
    if os.path.exists(cfg_path):
        with open(cfg_path) as f:
            cfg = json.load(f)
    cfg["central"] = {"enabled": True, "url": url, "apikey": resp["device_key"]}
    tmp = cfg_path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, cfg_path)
    return resp
