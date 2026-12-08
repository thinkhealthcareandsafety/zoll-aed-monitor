#!/usr/bin/env python3
"""
AED Monitor - Think Health Care and Safety
==========================================

Watches the Active Status Indicator (ASI) of a Defibtech Lifeline AED
(DDU-100 / DDU-120 family) with a Raspberry Pi camera mounted above the
handle, optionally listens for warning beeps, records everything and sends
alerts. Includes a web dashboard with live video.

How a Defibtech shows its state (from the Defibtech user manuals, and
measured on a real DDU-100: flash ~35-70 ms long, every ~5 s):
  * short GREEN flash every few seconds   -> passed self-test, ready
  * short RED flash (+ periodic beep)     -> needs attention: battery low or
                                             expired, pads, failed self-test
  * RED on continuously                    -> error, service required
  * no flash at all                        -> battery pack removed, 9 V status
                                             battery flat, AED missing/defective
  * light on continuously                  -> AED switched on (in use / test)

Because the flash is so short, the camera runs at 25 frames/s in raw YUV
(no JPEG work on the Pi) and every frame is analysed for a brightness jump
inside the box, then the colour of the jump is read.

Two files (aedmon.py = monitor, dashboard.html = web page), no OpenCV. Needs:  python3, python3-pil, rpicam-apps
(and alsa-utils for the optional microphone; python3-numpy is optional and gives the exact beep pitch).

Beeps (measured on a real DDU-100 with a USB microphone): a very short chirp (~0.1 s) that rises
from ~2100 to ~3200 Hz, every ~10 s, in bursts; then silence for ~30 min; then a new burst.
Every beep is stored in the table `beeplog` (time, length, pitch, loudness, gap) and can be
downloaded at /api/beeps.csv.

    python3 aedmon.py                     run (the dashboard is off until you ask for it)
    python3 aedmon.py --demo              simulated AED, no camera needed
    python3 aedmon.py --dashboard         switch the dashboard on for 30 minutes (off, always, or N minutes)
    python3 aedmon.py --show-password     print the dashboard password
    python3 aedmon.py --update            install the newest version from GitHub
    python3 aedmon.py --rollback          go back to the version before the last update
    sudo python3 aedmon.py --install-service   start automatically on boot

Open the dashboard at  http://<pi-address>:8080
"""
import argparse
import base64
import collections
import copy
import datetime
import fcntl
import hmac
import html
import io
import json
import logging
import logging.handlers
import math
import random
import os
import queue
import re
import secrets
import shutil
import smtplib
import socket
import sqlite3
import statistics
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

import callmgr   # call-list safety rules (refuses emergency numbers)
import climate   # cabinet temperature and humidity sensor
import callflow  # call button: hold detection and calling the contacts in order
import baresip_ctl  # talks to baresip (VoIP) over its local control port
import zollwindow   # ZOLL AED Plus: reads the status window (green tick / red X) with the rule zolltrain.py learned
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from PIL import Image, ImageChops, ImageDraw
except ImportError:
    sys.exit("Pillow is missing. Install it with:  sudo apt install -y python3-pil")

try:                      # optional: exact pitch and 50 ms timing for the beep log (apt install python3-numpy)
    import numpy as np
except ImportError:
    np = None

VERSION = "4.14.0"
HERE = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger("aedmon")
mono = time.monotonic   # for durations: immune to clock jumps (the Pi has no RTC)

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
DEFAULT_CONFIG = {
    "site": {"name": "AED 1", "location": "",
             "aed_model": "", "aed_serial": "", "installed": "", "last_service": "", "contact": "",
             "pads_expiry": "", "battery_expiry": ""},      # dates as YYYY-MM-DD; shown on the dashboard
    "aed": {"profile": "zoll_aed_plus"},   # which AED is in the cabinet: how the camera reads it (PROFILES)
    "zoll": {                     # ZOLL AED Plus only (aed.profile = zoll_aed_plus); docs/zoll-camera-training.md
        "tick_seconds": 10,       # the green tick must be read this long before the AED counts as ready
        "x_seconds": 60,          # the red X must be read this long before "not ready" (it shows ~5 s at power-on)
        "unclear_seconds": 120,   # window not readable this long = "not readable" warning
        "fps": 2,                 # pictures a second: the window is a still symbol, no flash to catch
    },
    "camera": {
        "format": "yuv",          # yuv (fast, recommended) or mjpeg (fallback)
        "width": 640, "height": 480,
        "fps": 25,                # the status flash lasts only ~50 ms
        "ev": -1.0,               # darker picture keeps the flash colour readable
        "shutter": 0,             # microseconds, 0 = automatic
        "flip": True,             # camera mounted upside down
        "crop": [0.0, 0.0, 1.0, 1.0],  # digital zoom on the sensor (Zoom button)
        "quality": 80,            # JPEG quality of the live view
    },
    "detection": {
        "roi": None,              # [x, y, w, h] box around the status window
        "flash_delta": 35,        # brightness jump (0-255) that counts as a flash
        "min_sat": 0.5,           # colour strength 0-1 to call red/green (measured: lit LED > 0.5)
        "min_bright": 160,        # 0-255: a lit LED is >= 170; the dark window and skin stay below
        "min_frac": 0.03,         # share of box that must light up
        "flash_timeout": 30,      # detection window: no green flash for 30 s = problem (6 x 5 s)
        "steady_seconds": 3,      # light on this long = steady (not a flash)
        "period_min": 2.0,        # normal flash period range (s)
        "period_max": 10.0,
        "confirm_seconds": 20,    # a new status must last this long
        "find_seconds": 30,       # auto-find duration (catches ~6 flashes)
        "auto_refind": True,      # search again if the flash is lost
        "refind_after": 60,       # seconds of "no flash" before searching
    },
    "audio": {"enabled": False, "device": "default", "freq_min": 1800,
              "freq_max": 3150, "tone_ratio": 0.5, "min_rms": 300, "snr": 6, "sweep": 300, "loud_x": 1.5, "max_len": 0.4,
              "beeps_for_alert": 2},
    "alerts": {
        "min_level": "warning",   # warning or critical
        "repeat_hours": 4,        # remind while the problem continues (0 = never)
        "send_recovery": True,
        "heartbeat_hour": 9,      # daily "still running" message (-1 = off)
        "max_per_hour": 10,       # flood protection
        "ping_url": "",           # dead-man's switch, e.g. healthchecks.io
        "telegram": {"enabled": False, "token": "", "chat_id": ""},
        "whatsapp": {"enabled": False, "phone": "", "apikey": ""},
        "email": {"enabled": False, "host": "", "port": 587, "tls": True,
                  "user": "", "password": "", "sender": "", "to": ""},
        "webhook": {"enabled": False, "url": ""},
    },
    "door": {"enabled": False,    # magnetic reed switch between a GPIO pin and GND (wired normally-closed)
             "gpio": 17,          # GPIO number (physical pin 11); pin 9 is GND
             "open_alert_minutes": 5,   # warn when the door stays open this long
             "invert": False},    # True for a normally-open switch (door shut = open circuit)
    "climate": {"enabled": False,  # temperature and humidity sensor (SHT4x or SHT3x on I2C: pins 3 and 5)
                "sensor": "sht4x", "bus": 1, "address": 68,   # sht4x, sht3x or dht22; I2C: 68 = 0x44
                "gpio": 22,       # dht22 only: data pin (GPIO22 = physical pin 15)
                "interval": 30,   # seconds between readings
                "temp_offset": 0.0, "hum_offset": 0.0,        # calibration against a reference thermometer
                # limits from the Defibtech DDU-2000 manual (operating range 0 to 50 C, up to 95 % humidity)
                "temp_low_warn": 5.0, "temp_low_crit": 0.0, "temp_high_warn": 45.0, "temp_high_crit": 50.0,
                "hum_high_warn": 90.0, "hum_high_crit": 95.0,
                "alert_delay_minutes": 10},   # a reading must stay out of range this long before an alert
    "call": {"enabled": False,    # emergency call button (baresip); the list is the company's own team, in order
             "ring_seconds": 30,  # how long to ring one contact before the next one
             "gpio": 27,          # push button between this GPIO (physical pin 13) and GND (pin 14)
             "hold_seconds": 3,   # hold the button this long to call (a short press only writes a log line)
             "list": []},         # [{"name": "...", "target": "sip:user@host or a phone number"}]; emergency numbers are refused
    "web": {"host": "", "port": 8080, "password": "",    # host "" = all IPv4 + IPv6 addresses
            "on_demand": True},       # dashboard only after: python3 aedmon.py --dashboard
    "storage": {"retention_days": 90, "max_snapshots": 300},
    "central": {"enabled": False,  # report to the central fleet platform (docs/central-server.md)
                "url": "",         # https://central.example.com
                "apikey": ""},     # this Pi's own key; written by  python3 aedmon.py --enroll URL --token CODE
}
RANGES = {
    "camera.width": (320, 1920), "camera.height": (240, 1080), "camera.fps": (5, 40),
    "camera.ev": (-8, 8), "camera.shutter": (0, 100000), "camera.quality": (30, 95),
    "detection.flash_delta": (8, 200), "detection.min_sat": (0.05, 1.0),
    "detection.min_bright": (0, 255), "detection.min_frac": (0.005, 0.9),
    "detection.flash_timeout": (6, 600), "detection.steady_seconds": (1, 60),
    "detection.period_min": (0.5, 60), "detection.period_max": (1, 120),
    "detection.confirm_seconds": (0, 600), "detection.find_seconds": (6, 120),
    "detection.refind_after": (10, 3600),
    "audio.freq_min": (200, 3900), "audio.freq_max": (200, 3900),
    "audio.tone_ratio": (0.05, 1), "audio.snr": (1.5, 200), "audio.sweep": (0, 2000), "audio.loud_x": (1, 50), "audio.max_len": (0.1, 5), "audio.min_rms": (1, 30000),
    "audio.beeps_for_alert": (1, 100),
    "alerts.repeat_hours": (0, 168), "alerts.heartbeat_hour": (-1, 23),
    "alerts.max_per_hour": (1, 120), "alerts.email.port": (1, 65535),
    "web.port": (1024, 65535), "storage.retention_days": (1, 3650),
    "storage.max_snapshots": (10, 20000),
    "door.gpio": (2, 27), "door.open_alert_minutes": (1, 1440),
    "climate.bus": (0, 20), "climate.gpio": (2, 27), "climate.address": (3, 119), "climate.interval": (5, 600),
    "climate.temp_offset": (-10, 10), "climate.hum_offset": (-20, 20),
    "climate.temp_low_warn": (-20, 30), "climate.temp_low_crit": (-30, 30),
    "climate.temp_high_warn": (20, 80), "climate.temp_high_crit": (20, 90),
    "climate.hum_high_warn": (30, 100), "climate.hum_high_crit": (30, 100),
    "climate.alert_delay_minutes": (0, 240),
    "zoll.tick_seconds": (2, 600), "zoll.x_seconds": (5, 3600), "zoll.unclear_seconds": (10, 3600),
    "zoll.fps": (1, 10),
    "call.ring_seconds": (10, 120), "call.gpio": (2, 27), "call.hold_seconds": (1, 10),
}
TEMP_DEFAULT_PASSWORD = "pi@1122"   # temporary default for new units; replace with --set-password
SECRET_KEYS = {"token", "apikey", "password"}
SECRET_MASK = "__set__"

# status -> (level, title, help text)
STATUS = {
    "STARTING": ("info", "Starting", "Watching for the status flash."),
    "FINDING": ("info", "Locating light", "Searching the picture for the flashing status window."),
    "NO_ROI": ("warning", "Light not located", "Use Auto-find or adjust the box around the status window."),
    "READY": ("ok", "Ready", "Green flash: the AED passed its self-test and is ready for use."),
    "ATTENTION": ("critical", "AED needs attention",
                  "Red flash: battery low or expired, pads expired or missing, or a self-test failed. "
                  "Switch the AED on and listen to its voice prompt."),
    "SERVICE": ("critical", "Service required",
                "Red light on continuously: the AED found an internal error."),
    "IN_USE": ("critical", "AED switched on",
               "The status light is on continuously: the AED is on, in use or being tested."),
    "DARK": ("critical", "No status flash",
             "No flash seen: battery pack removed, 9 V status battery flat, AED missing or defective."),
    "IRREGULAR": ("warning", "Irregular flashing", "The flash rhythm is not normal."),
    "UNCLEAR": ("warning", "Flash colour unclear",
                "A flash is seen but its colour cannot be read. Adjust the box, focus or exposure."),
    "OVEREXPOSED": ("warning", "Picture too bright", "Lower the exposure or re-aim the camera."),
    "BEEPING": ("critical", "AED beeping", "Repeated warning beeps heard."),
    "CAMERA_ERROR": ("critical", "Camera error", "No new pictures from the camera."),
}
# AED models the monitor can read. The status codes stay the same for every model (Central, alerts and history
# understand them); a ZOLL cabinet shows its own titles and help texts.
PROFILES = ("defibtech_lifeline", "zoll_aed_plus")
STATUS_ZOLL = {
    "STARTING": ("info", "Starting", "Reading the ZOLL status window."),
    "NO_ROI": ("warning", "Camera not taught",
               "Teach the camera the ZOLL status window on the Pi: zolltrain.py find, collect, fit "
               "(docs/zoll-camera-training.md). The monitor picks the new rule up by itself."),
    "READY": ("ok", "Ready", "Green tick in the status window: the AED passed its last self-test and is ready for use."),
    "ATTENTION": ("critical", "AED not ready (red X)",
                  "Red X in the status window: a self-test failed, the batteries are low or flat, or the pads are not "
                  "plugged in. Check the pad cable, then hold On/Off for 5 s for a self-test. If it fails, replace all "
                  "10 batteries (press Battery Reset only with new cells). If the X stays, take the AED out of service "
                  "and call ZOLL."),
    "UNCLEAR": ("warning", "Status window not readable",
                "The camera cannot read the status window: covered, too dark, the AED moved or taken away. Check the "
                "cabinet. If the light there has changed, teach the camera again (zolltrain.py collect, then fit)."),
    "BEEPING": ("critical", "AED beeping",
                "Beeping heard. A ZOLL AED Plus beeps once a minute when its batteries are low: replace all 10."),
}


def is_zoll(cfg):
    return (cfg.get("aed") or {}).get("profile") == "zoll_aed_plus"


def status_info(cfg, code):
    """(level, title, help text) of a status code, in the words of the AED model in this cabinet."""
    if is_zoll(cfg) and code in STATUS_ZOLL:
        return STATUS_ZOLL[code]
    return STATUS[code]


LEVEL_RANK = {"ok": 0, "info": 1, "warning": 2, "critical": 3}
QUICK_STATUS = {"STARTING", "FINDING", "NO_ROI"}


def clamp_path(path, v):
    r = RANGES.get(path)
    if r and isinstance(v, (int, float)) and not isinstance(v, bool):
        v = min(max(v, r[0]), r[1])
    return v


def coerce(value, ref):
    """Convert value to the type of the default ref."""
    try:
        if isinstance(ref, bool):
            return value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
        if isinstance(ref, int):
            return int(float(value))
        if isinstance(ref, float):
            f = float(value)
            return f if math.isfinite(f) else ref
        if isinstance(ref, str):
            return str(value)[:500]
        if isinstance(ref, list):
            if isinstance(value, list) and len(value) == len(ref):
                return [coerce(v, r) for v, r in zip(value, ref)]
            return ref
    except (TypeError, ValueError, OverflowError):
        return ref
    return value


def deep_merge(base, over, path=""):
    out = copy.deepcopy(base)
    if not isinstance(over, dict):
        return out
    for k, v in over.items():
        if k not in out:
            continue
        p = path + k
        if isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = deep_merge(out[k], v, p + ".")
        elif k == "roi":
            out[k] = valid_roi(v)
        elif k == "crop":
            out[k] = valid_crop(v)
        elif k == "format":
            out[k] = v if v in ("yuv", "mjpeg") else out[k]
        elif path == "climate." and k == "sensor":
            out[k] = v if v in climate.KINDS else out[k]
        elif path == "call." and k == "list":
            out[k] = callmgr.clean_list(v if isinstance(v, list) else [])[0][:10]
        else:
            out[k] = clamp_path(p, coerce(v, out[k]))
    if path == "alerts." and out.get("min_level") not in ("warning", "critical"):
        out["min_level"] = "warning"
    return out


def valid_roi(v):
    try:
        x, y, w, h = [float(a) for a in v]
        if not all(math.isfinite(a) for a in (x, y, w, h)):
            return None
    except (TypeError, ValueError):
        return None
    x, y = min(max(x, 0.0), 0.98), min(max(y, 0.0), 0.98)
    w, h = min(max(w, 0.01), 1.0 - x), min(max(h, 0.01), 1.0 - y)
    return [round(x, 4), round(y, 4), round(w, 4), round(h, 4)]


def valid_crop(v):
    r = valid_roi(v)
    if not r or r[2] < 0.1 or r[3] < 0.1:
        return [0.0, 0.0, 1.0, 1.0]
    return r


def masked(cfg):
    out = copy.deepcopy(cfg)

    def walk(d):
        for k, v in d.items():
            if isinstance(v, dict):
                walk(v)
            elif k in SECRET_KEYS and v:
                d[k] = SECRET_MASK
    walk(out)
    return out


def unmask(new, old):
    if not isinstance(new, dict):
        return {}
    for k, v in list(new.items()):
        if isinstance(v, dict) and isinstance(old.get(k), dict):
            unmask(v, old[k])
        elif k in SECRET_KEYS and v == SECRET_MASK:
            new[k] = old.get(k, "")
    return new


def secret_values(cfg):
    out = []

    def walk(d):
        for k, v in d.items():
            if isinstance(v, dict):
                walk(v)
            elif k in SECRET_KEYS and isinstance(v, str) and len(v) >= 4:
                out.append(v)
    walk(cfg)
    return out


def fmt_dur(s):
    s = int(max(s, 0))
    if s < 60:
        return "%d s" % s
    if s < 3600:
        return "%d min" % (s // 60)
    if s < 86400:
        return "%d h %d min" % (s // 3600, s % 3600 // 60)
    return "%d d %d h" % (s // 86400, s % 86400 // 3600)


def sd_notify(msg):
    """Tell systemd we are alive (used by the watchdog). No-op outside systemd."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(addr)
            s.sendall(msg.encode())
    except OSError:
        pass


# --------------------------------------------------------------------------
# Storage
# --------------------------------------------------------------------------
class Store:
    def __init__(self, path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS events(
                id INTEGER PRIMARY KEY, ts REAL, level TEXT, status TEXT,
                message TEXT, snapshot TEXT);
            CREATE TABLE IF NOT EXISTS minutes(
                ts REAL PRIMARY KEY, status TEXT, green REAL, red REAL,
                bright REAL, period REAL, beeps INTEGER);
            CREATE TABLE IF NOT EXISTS sysmin(
                ts REAL PRIMARY KEY, load1 REAL, cpu REAL, mem REAL, temp REAL,
                wifi REAL, fps REAL, dropped INTEGER, mon_cpu REAL);
            CREATE TABLE IF NOT EXISTS climate(
                ts REAL PRIMARY KEY, t_avg REAL, t_min REAL, t_max REAL,
                h_avg REAL, h_min REAL, h_max REAL);
            CREATE TABLE IF NOT EXISTS beeplog(
                ts REAL PRIMARY KEY, dur REAL, freq INTEGER, rms REAL,
                ratio REAL, gap REAL, kind TEXT);
            CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
        """)
        try:                                   # older databases: add the column (how a beep was found)
            self.db.execute("ALTER TABLE beeplog ADD COLUMN kind TEXT")
        except sqlite3.OperationalError:
            pass
        self.db.commit()

    def _run(self, sql, args=(), fetch=False):
        with self.lock:
            try:
                cur = self.db.execute(sql, args)
                if fetch:
                    return cur.fetchall()
                self.db.commit()
            except sqlite3.Error as e:      # disk full, corrupt file ...
                log.error("database error: %s", e)
                return [] if fetch else None

    def event(self, level, status, message, snapshot=""):
        self._run("INSERT INTO events(ts,level,status,message,snapshot) VALUES(?,?,?,?,?)",
                  (time.time(), level, status, message, snapshot))

    def minute(self, ts, status, green, red, bright, period, beeps):
        self._run("INSERT OR REPLACE INTO minutes VALUES(?,?,?,?,?,?,?)",
                  (ts, status, green, red, bright, period, beeps))

    def sysminute(self, ts, load1, cpu, mem, temp, wifi, fps, dropped, mon_cpu):
        self._run("INSERT OR REPLACE INTO sysmin VALUES(?,?,?,?,?,?,?,?,?)",
                  (ts, load1, cpu, mem, temp, wifi, fps, dropped, mon_cpu))

    def climate_minute(self, ts, row):
        self._run("INSERT OR REPLACE INTO climate VALUES(?,?,?,?,?,?,?)", (ts,) + tuple(row))

    def climate_many(self, rows):
        with self.lock:
            try:
                self.db.executemany("INSERT OR REPLACE INTO climate VALUES(?,?,?,?,?,?,?)", rows)
                self.db.commit()
            except sqlite3.Error as e:
                log.error("database error: %s", e)

    def beep(self, ts, dur, freq, rms, ratio, gap, kind=""):
        self._run("INSERT OR REPLACE INTO beeplog(ts,dur,freq,rms,ratio,gap,kind) VALUES(?,?,?,?,?,?,?)",
                  (ts, dur, freq, rms, ratio, gap, kind))

    def beeplog(self, limit=500, since=0):
        return self._run("SELECT ts,dur,freq,rms,ratio,gap FROM beeplog WHERE ts>=? "
                         "ORDER BY ts DESC LIMIT ?", (since, limit), fetch=True) or []

    def events(self, limit=100, offset=0, level="", text=""):
        where, args = [], []
        if level in LEVEL_RANK:
            where.append("level=?")
            args.append(level)
        if text:
            where.append("(message LIKE ? OR status LIKE ?)")
            args += ["%" + text + "%"] * 2
        rows = self._run("SELECT ts,level,status,message,snapshot FROM events%s "
                         "ORDER BY ts DESC LIMIT ? OFFSET ?" % (" WHERE " + " AND ".join(where) if where else ""),
                         tuple(args) + (limit, offset), fetch=True)
        return [dict(zip(("ts", "level", "status", "message", "snapshot"), r)) for r in rows]

    def notable(self, since, limit=60):
        """Problems and warnings since a time (newest first), for the report."""
        rows = self._run("SELECT ts,level,status,message FROM events WHERE ts>=? AND level IN ('critical','warning') "
                         "ORDER BY ts DESC LIMIT ?", (since, limit), fetch=True) or []
        return [dict(zip(("ts", "level", "status", "message"), r)) for r in rows]

    # worst status first: what a bucket of minutes is called when it held several statuses
    WORST = ("CAMERA_ERROR", "SERVICE", "ATTENTION", "BEEPING", "DARK", "IN_USE", "UNCLEAR", "IRREGULAR",
             "OVEREXPOSED", "NO_ROI", "READY", "FINDING", "STARTING")

    def trends(self, hours):
        """Everything the Trends page draws, thinned to about 600 points per series."""
        now = time.time()
        since = now - hours * 3600
        bucket = max(60, int(hours * 3600 / 600) // 60 * 60)
        by = {}
        for b, status, n in self._run("SELECT CAST(ts/? AS INTEGER), status, COUNT(*) FROM minutes "
                                      "WHERE ts>=? GROUP BY 1,2", (bucket, since), fetch=True):
            by.setdefault(b, {})[status] = n
        status_rows = []
        for b in sorted(by):
            c = by[b]
            worst = next((w for w in self.WORST if w in c), next(iter(c)))
            status_rows.append([b * bucket, worst, sum(c.values()), c.get("READY", 0)])
        daily = {}
        for d, status, n in self._run("SELECT date(ts,'unixepoch','localtime'), status, COUNT(*) FROM minutes "
                                      "WHERE ts>=? GROUP BY 1,2", (since,), fetch=True):
            row = daily.setdefault(d, {"d": d, "ready": 0, "warning": 0, "critical": 0, "info": 0, "total": 0})
            level = STATUS.get(status, ("info",))[0]
            row["ready" if level == "ok" else level] += n
            row["total"] += n
        sysrows = [[round(v, 2) if isinstance(v, float) else v for v in r] for r in self._run(
            "SELECT CAST(ts/? AS INTEGER)*?, AVG(load1), AVG(cpu), AVG(mem), MAX(temp), AVG(wifi), "
            "AVG(fps), SUM(dropped), AVG(mon_cpu) FROM sysmin WHERE ts>=? GROUP BY 1 ORDER BY 1",
            (bucket, bucket, since), fetch=True)]
        flashrows = [[round(v, 2) if isinstance(v, float) else v for v in r] for r in self._run(
            "SELECT CAST(ts/? AS INTEGER)*?, SUM(green), SUM(red), AVG(period) FROM minutes "
            "WHERE ts>=? GROUP BY 1 ORDER BY 1", (bucket, bucket, since), fetch=True)]
        climaterows = [[round(v, 2) if isinstance(v, float) else v for v in r] for r in self._run(
            "SELECT CAST(ts/? AS INTEGER)*?, AVG(t_avg), MIN(t_min), MAX(t_max), AVG(h_avg), MIN(h_min), MAX(h_max) "
            "FROM climate WHERE ts>=? GROUP BY 1 ORDER BY 1", (bucket, bucket, since), fetch=True)]
        # one pass over the minutes: outages (consecutive problem minutes) and monitor downtime
        total = ready = problem = down = longest = run = prev = 0
        outages = 0
        first = None
        for ts, status in self._run("SELECT ts,status FROM minutes WHERE ts>=? ORDER BY ts", (since,), fetch=True):
            first = first or ts
            if prev and ts - prev > 150:
                down += int((ts - prev) / 60) - 1
                run = 0
            prev = ts
            total += 1
            ready += status == "READY"
            if STATUS.get(status, ("info",))[0] == "critical":
                problem += 1
                run += 1
                if run == 1:
                    outages += 1
                longest = max(longest, run)
            else:
                run = 0
        span = int((now - first) / 60) if first else 0
        incidents = self._run("SELECT COUNT(*) FROM events WHERE ts>=? AND level='critical'", (since,), fetch=True)
        fl = self._run("SELECT SUM(green), SUM(red), AVG(period) FROM minutes WHERE ts>=?", (since,), fetch=True)
        return {"hours": hours, "bucket": bucket, "since": since, "now": now, "status": status_rows,
                "daily": [daily[k] for k in sorted(daily)], "sys": sysrows, "flash": flashrows, "climate": climaterows,
                "summary": {"ready_pct": round(100.0 * ready / total, 1) if total else None,
                            "problem_min": problem, "outages": outages, "longest_outage_min": longest,
                            "incidents": incidents[0][0] if incidents else 0,
                            "coverage_pct": round(min(100.0, 100.0 * total / span), 1) if span > 5 else None,
                            "monitor_down_min": down,
                            "flashes_green": int(fl[0][0] or 0) if fl else 0,
                            "flashes_red": int(fl[0][1] or 0) if fl else 0,
                            "avg_period": round(fl[0][2], 1) if fl and fl[0][2] else None}}

    def minutes(self, since):
        rows = self._run("SELECT ts,status,green,red,period FROM minutes WHERE ts>=? ORDER BY ts",
                         (since,), fetch=True)
        return [list(r) for r in rows]

    def ready_share(self, since):
        rows = self._run("SELECT status, COUNT(*) FROM minutes WHERE ts>=? GROUP BY status",
                         (since,), fetch=True)
        total = sum(n for _, n in rows)
        return (sum(n for s, n in rows if s == "READY") / total) if total else None

    def purge(self, days):
        cutoff = time.time() - days * 86400
        self._run("DELETE FROM events WHERE ts<?", (cutoff,))
        self._run("DELETE FROM minutes WHERE ts<?", (cutoff,))
        self._run("DELETE FROM sysmin WHERE ts<?", (cutoff,))
        self._run("DELETE FROM climate WHERE ts<?", (cutoff,))
        self._run("DELETE FROM beeplog WHERE ts<?", (cutoff,))


# --------------------------------------------------------------------------
# Alerts
# --------------------------------------------------------------------------
def http_request(url, data=None, headers=None, timeout=20):
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(500)


def multipart(fields, files):
    boundary = "aedmon" + secrets.token_hex(12)
    out = io.BytesIO()
    for k, v in fields.items():
        out.write(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"
                   % (boundary, k, v)).encode())
    for k, (name, data, ctype) in files.items():
        out.write(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                   "Content-Type: %s\r\n\r\n" % (boundary, k, name, ctype)).encode())
        out.write(data + b"\r\n")
    out.write(("--%s--\r\n" % boundary).encode())
    return out.getvalue(), "multipart/form-data; boundary=" + boundary


class Alerter:
    RETRY = (5, 30, 120, 600)      # keeps trying for ~12 minutes (Wi-Fi drop-outs)

    def __init__(self, monitor):
        self.m = monitor
        self.q = queue.Queue(maxsize=200)
        self.active = None          # status we last alerted about
        self.last_alert = 0.0       # monotonic
        self.last_heartbeat_day = None
        self.sent_times = collections.deque()
        self.suppressed = 0
        self.notice_times = {}
        self.results = collections.deque(maxlen=20)
        threading.Thread(target=self._worker, name="alerts", daemon=True).start()

    def channels(self):
        a = self.m.cfg["alerts"]
        return [k for k in ("telegram", "whatsapp", "email", "webhook") if a[k]["enabled"]]

    def on_change(self, old, new, detail, snapshot):
        a = self.m.cfg["alerts"]
        level = STATUS[new][0]
        if LEVEL_RANK[level] >= LEVEL_RANK[a["min_level"]]:
            self.active, self.last_alert = new, mono()
            self.send(new, detail, snapshot, "ALERT")
        elif new == "READY" and self.active:
            if a["send_recovery"]:
                self.send(new, detail, snapshot, "RECOVERED")
            self.active = None

    def tick(self, now, status, detail):
        a = self.m.cfg["alerts"]
        if self.active and a["repeat_hours"] > 0 and now - self.last_alert >= a["repeat_hours"] * 3600:
            self.last_alert = now
            self.send(status, detail, None, "REMINDER")
        lt = time.localtime()
        if a["heartbeat_hour"] == lt.tm_hour and self.last_heartbeat_day != lt.tm_yday:
            self.last_heartbeat_day = lt.tm_yday
            self.send(status, detail, None, "DAILY CHECK")

    def send(self, status, detail, snapshot, kind):
        level, title, _ = status_info(self.m.cfg, status)
        self.queue(kind, level, title, detail, snapshot, status)

    def notice(self, key, level, title, detail, cooldown=6 * 3600):
        now = mono()
        if now - self.notice_times.get(key, -1e9) < cooldown:
            return
        self.notice_times[key] = now
        self.queue("NOTICE", level, title, detail, None, key)

    def queue(self, kind, level, title, detail, snapshot, status):
        if not self.channels():
            return
        now = mono()
        while self.sent_times and now - self.sent_times[0] > 3600:
            self.sent_times.popleft()
        if len(self.sent_times) >= self.m.cfg["alerts"]["max_per_hour"] and kind != "TEST":
            self.suppressed += 1
            log.warning("alert flood protection: %s %s not sent", kind, title)
            return
        self.sent_times.append(now)
        if self.suppressed:
            detail += "\n(%d earlier alerts were held back by flood protection)" % self.suppressed
            self.suppressed = 0
        site = self.m.cfg["site"]
        icon = {"ok": "✅", "info": "ℹ️", "warning": "⚠️",
                "critical": "\U0001f6a8"}[level]
        where = site["name"] + (" - " + site["location"] if site["location"] else "")
        text = "%s %s: %s\n%s\n%s\n%s" % (icon, kind, title, detail, where,
                                          time.strftime("%d %b %Y %H:%M"))
        try:
            self.q.put_nowait({"status": status, "level": level, "kind": kind, "title": title,
                               "detail": detail, "site": site["name"],
                               "location": site["location"], "text": text,
                               "snapshot": snapshot, "ts": time.time()})
        except queue.Full:
            log.error("alert queue full, dropping %s", title)

    def _clean(self, err):
        for s in secret_values(self.m.cfg):
            err = err.replace(s, "***")
        return err[:200]

    def _worker(self):
        while True:
            msg = self.q.get()
            for ch in self.channels():
                ok, err = False, ""
                for attempt, wait in enumerate((0,) + self.RETRY):
                    time.sleep(wait)
                    try:
                        getattr(self, "_send_" + ch)(self.m.cfg["alerts"][ch], msg)
                        ok = True
                        break
                    except Exception as e:
                        err = self._clean(str(e))
                        log.warning("alert via %s failed (try %d): %s", ch, attempt + 1, err)
                self.results.appendleft({"ts": time.time(), "channel": ch, "ok": ok,
                                         "kind": msg["kind"], "error": err})
                if ok:
                    log.info("alert %s via %s: sent", msg["kind"], ch)
                else:
                    self.m.store.event("warning", "ALERT_FAILED",
                                       "Could not send %s alert via %s: %s" % (msg["kind"], ch, err))

    def _snap_bytes(self, msg):
        p = msg.get("snapshot")
        if p and os.path.exists(p):
            with open(p, "rb") as f:
                return f.read()
        return None

    def _send_telegram(self, c, msg):
        base = "https://api.telegram.org/bot%s/" % c["token"]
        img = self._snap_bytes(msg)
        if img:
            body, ctype = multipart({"chat_id": c["chat_id"], "caption": msg["text"][:1000]},
                                    {"photo": ("aed.jpg", img, "image/jpeg")})
            http_request(base + "sendPhoto", body, {"Content-Type": ctype})
        else:
            body = urllib.parse.urlencode({"chat_id": c["chat_id"], "text": msg["text"]}).encode()
            http_request(base + "sendMessage", body)

    def _send_whatsapp(self, c, msg):
        q = urllib.parse.urlencode({"phone": c["phone"], "text": msg["text"], "apikey": c["apikey"]})
        http_request("https://api.callmebot.com/whatsapp.php?" + q)

    def _send_webhook(self, c, msg):
        body = json.dumps({k: v for k, v in msg.items() if k != "snapshot"}).encode()
        http_request(c["url"], body, {"Content-Type": "application/json"})

    def _send_email(self, c, msg):
        em = EmailMessage()
        em["Subject"] = "[AED] %s: %s - %s" % (msg["kind"], msg["title"], msg["site"])
        em["From"] = c["sender"] or c["user"]
        em["To"] = c["to"]
        em.set_content(msg["text"])
        img = self._snap_bytes(msg)
        if img:
            em.add_attachment(img, maintype="image", subtype="jpeg", filename="aed.jpg")
        with smtplib.SMTP(c["host"], int(c["port"]), timeout=30) as s:
            if c["tls"]:
                s.starttls()
            if c["user"]:
                s.login(c["user"], c["password"])
            s.send_message(em)



# --------------------------------------------------------------------------
# Frames and frame sources
# --------------------------------------------------------------------------
class Frame:
    """One camera picture as Y (full size) + U, V (half size) planes."""
    __slots__ = ("t", "w", "h", "y", "u", "v", "jpeg")

    def __init__(self, t, w, h, y, u, v, jpeg=None):
        self.t, self.w, self.h, self.y, self.u, self.v, self.jpeg = t, w, h, y, u, v, jpeg


def planes_from_image(img):
    """PIL image -> (w, h, Y, U, V) with U/V at half resolution."""
    w, h = img.size
    w, h = w - w % 2, h - h % 2
    if img.size != (w, h):
        img = img.crop((0, 0, w, h))
    yy, cb, cr = img.convert("YCbCr").split()
    half = (w // 2, h // 2)
    return w, h, yy.tobytes(), cb.resize(half).tobytes(), cr.resize(half).tobytes()


def frame_to_jpeg(f, quality=80):
    if f.jpeg:
        return f.jpeg
    yy = Image.frombytes("L", (f.w, f.h), f.y)
    u = Image.frombytes("L", (f.w // 2, f.h // 2), f.u).resize((f.w, f.h))
    v = Image.frombytes("L", (f.w // 2, f.h // 2), f.v).resize((f.w, f.h))
    bio = io.BytesIO()
    Image.merge("YCbCr", (yy, u, v)).convert("RGB").save(bio, "JPEG", quality=quality)
    return bio.getvalue()


MAX_BUF = 8 * 1024 * 1024


def split_jpegs(stream, stop):
    buf = b""
    while not stop.is_set():
        chunk = stream.read(16384)
        if not chunk:
            return
        buf += chunk
        if len(buf) > MAX_BUF:          # garbage stream: never let memory grow
            log.warning("camera stream out of sync, resetting buffer")
            buf = b""
            continue
        while True:
            a = buf.find(b"\xff\xd8")
            b = buf.find(b"\xff\xd9", a + 2) if a >= 0 else -1
            if a < 0 or b < 0:
                if a > 0:
                    buf = buf[a:]
                break
            yield buf[a:b + 2]
            buf = buf[b + 2:]


def yuv_frames(stream, w, h, stop):
    y_size, c_size = w * h, (w // 2) * (h // 2)
    size = y_size + 2 * c_size
    while not stop.is_set():
        data = stream.read(size)
        if not data or len(data) < size:
            return
        yield Frame(mono(), w, h, data[:y_size], data[y_size:y_size + c_size], data[y_size + c_size:])


def mjpeg_frames(stream, stop):
    for j in split_jpegs(stream, stop):
        img = Image.open(io.BytesIO(j))
        img.draft("YCbCr", (img.width // 2, img.height // 2))
        w, h, yy, u, v = planes_from_image(img)
        yield Frame(mono(), w, h, yy, u, v, j)


DEMO_SCRIPT = (   # (seconds, what the simulated AED does)
    (70, "green"), (30, "red"), (15, "red_on"), (25, "off"), (15, "green_on"), (25, "green"))


def demo_frames(stop, fps=25):
    """Simulated Defibtech handle seen from above, cycling through its states."""
    W, H = 640, 480
    base = Image.new("RGB", (W, H), (70, 74, 80))
    d = ImageDraw.Draw(base)
    d.rounded_rectangle((90, 120, 560, 420), 60, fill=(228, 196, 20))       # yellow handle
    d.rounded_rectangle((150, 60, 490, 160), 40, fill=(45, 45, 48))         # grip
    d.rounded_rectangle((380, 250, 440, 280), 14, fill=(110, 92, 70))       # status window
    d.text((180, 330), "DEMO  defibtech LIFELINE", fill=(60, 50, 10))
    cycle = sum(s for s, _ in DEMO_SCRIPT)
    t0 = time.time()
    n = 0
    while not stop.is_set():
        t = (time.time() - t0) % cycle
        for secs, mode in DEMO_SCRIPT:
            if t < secs:
                break
            t -= secs
        flash = (t % 5.0) < 0.06
        colour = None
        if mode == "green" and flash or mode == "green_on":
            colour = (60, 255, 90)
        elif mode == "red" and flash or mode == "red_on":
            colour = (255, 40, 60)
        img = base.copy()
        dd = ImageDraw.Draw(img)
        if colour:
            dd.rounded_rectangle((380, 250, 440, 280), 14, fill=colour)
            dd.rounded_rectangle((398, 258, 424, 272), 7, fill=(255, 255, 255))
        dd.line([(0, 470 + n % 7), (W, 470 + n % 7)], fill=(90, 90, 90))   # sensor noise
        n += 1
        w, h, yy, u, v = planes_from_image(img)
        yield Frame(mono(), w, h, yy, u, v)
        time.sleep(1.0 / fps)


def pixel_colour(yv, u, v, min_sat, min_bright):
    """Return 'R', 'G', 'W' (white/overexposed) or None for one YUV sample."""
    r = yv + 1.402 * v
    g = yv - 0.344 * u - 0.714 * v
    b = yv + 1.772 * u
    mx = max(r, g, b)
    mn = min(r, g, b)
    if mx <= 0:
        return None
    sat = (mx - mn) / mx
    if yv >= 235 and sat < 0.25:
        return "W"
    if sat < min_sat or mx < min_bright:
        return None
    d = mx - mn
    if mx == r:
        hue = (60 * (g - b) / d) % 360
    elif mx == g:
        hue = 60 * (b - r) / d + 120
    else:
        hue = 60 * (r - g) / d + 240
    if hue < 15 or hue > 335:        # measured on a DDU-100: lit red ASI; skin/brown window excluded
        return "R"
    if 80 <= hue <= 170:
        return "G"
    return None


# --------------------------------------------------------------------------
# System numbers for the dashboard (CPU, memory, power, Wi-Fi ...)
# --------------------------------------------------------------------------
THROTTLE_FLAGS = ((0x1, "Under-voltage now"), (0x2, "CPU speed capped now"), (0x4, "Throttled now"),
                  (0x8, "Temperature limit now"), (0x10000, "Under-voltage since boot"),
                  (0x20000, "Speed was capped since boot"), (0x40000, "Was throttled since boot"),
                  (0x80000, "Temperature limit since boot"))


def run_text(cmd, timeout=4):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def net_info():
    """This Pi's network name and its Tailscale address (empty when Tailscale is not installed or signed out)."""
    out = {"host": socket.gethostname(), "tailscale": None}
    raw = run_text(["tailscale", "status", "--json"], 3)
    if raw:
        try:
            me = json.loads(raw).get("Self") or {}
            ips = me.get("TailscaleIPs") or []
            out["tailscale"] = {"name": (me.get("DNSName") or "").rstrip("."),
                                "ip": next((i for i in ips if "." in i), ""),
                                "online": bool(me.get("Online"))}
        except (ValueError, AttributeError):
            pass
    return out


class SysProbe:
    """Cheap reads of /proc and a few tiny commands. Nothing here may ever break the dashboard."""

    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.tick = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
        self.prev_cpu, self.prev_proc, self.cache = {}, {}, {}

    def cached(self, name, ttl, fn):
        now, hit = mono(), self.cache.get(name)
        if hit and now - hit[0] < ttl:
            return hit[1]
        try:
            val = fn()
        except Exception:
            log.debug("probe %s failed", name, exc_info=True)
            val = None
        self.cache[name] = (now, val)
        return val

    def cpu(self, key):
        """CPU busy % since the previous call with the same key."""
        try:
            with open("/proc/stat") as f:
                v = [int(x) for x in f.readline().split()[1:9]]
        except (OSError, ValueError):
            return None
        total, idle = sum(v), v[3] + v[4]
        prev, self.prev_cpu[key] = self.prev_cpu.get(key), (total - idle, total)
        if not prev or total <= prev[1]:
            return None
        return round(100.0 * (total - idle - prev[0]) / (total - prev[1]), 1)

    def proc(self, key, pid):
        """CPU % and memory of one process (the monitor itself, the camera program)."""
        try:
            with open("/proc/%d/stat" % pid) as f:
                st = f.read()
            rest = st[st.rindex(")") + 2:].split()
            ticks = int(rest[11]) + int(rest[12])                    # utime + stime
            with open("/proc/%d/statm" % pid) as f:
                rss = int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, IndexError):
            return None
        now, prev = mono(), self.prev_proc.get(key)
        self.prev_proc[key] = (pid, ticks, now)
        pct = None
        if prev and prev[0] == pid and now > prev[2]:
            pct = round(100.0 * (ticks - prev[1]) / self.tick / (now - prev[2]), 1)
        return {"cpu": pct, "rss_mb": round(rss / 1048576, 1)}

    @staticmethod
    def mem():
        try:
            with open("/proc/meminfo") as f:
                m = {k: int(v.split()[0]) for k, v in (l.split(":", 1) for l in f)}
            total, avail = m["MemTotal"], m["MemAvailable"]
        except (OSError, ValueError, KeyError):
            return None
        swap = m.get("SwapTotal", 0)
        return {"total_mb": total // 1024, "avail_mb": avail // 1024,
                "used_pct": round(100.0 * (total - avail) / total, 1),
                "swap_total_mb": swap // 1024, "swap_used_mb": (swap - m.get("SwapFree", 0)) // 1024}

    @staticmethod
    def temp():
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                return round(int(f.read()) / 1000, 1)
        except (OSError, ValueError):
            return None

    @staticmethod
    def wifi_dbm():
        try:
            with open("/proc/net/wireless") as f:
                for line in f.read().splitlines()[2:]:
                    parts = line.split()
                    if parts and parts[0].startswith("wlan"):
                        return float(parts[3].rstrip("."))
        except (OSError, ValueError, IndexError):
            pass
        return None

    def snapshot(self, children, key):
        """The numbers that are drawn live and stored every minute."""
        try:
            load = os.getloadavg()
        except OSError:
            load = (None, None, None)
        out = {"cpu": self.cpu(key), "load": [round(x, 2) if x is not None else None for x in load],
               "cores": os.cpu_count() or 1, "mem": self.mem(), "temp": self.temp(), "wifi_dbm": self.wifi_dbm(),
               "mon": self.proc("mon-" + key, os.getpid())}
        cam = children.get("camera")
        out["cam"] = self.proc("cam-" + key, cam.pid) if cam and cam.poll() is None else None
        return out

    def quick(self, children):
        return self.cached("quick", 1.5, lambda: self.snapshot(children, "ui"))

    def throttled(self):
        out = run_text(["vcgencmd", "get_throttled"])
        try:
            v = int(out.split("=")[1], 16)
        except (IndexError, ValueError):
            return None
        return {"raw": v, "flags": [name for bit, name in THROTTLE_FLAGS if v & bit]}

    def wifi_link(self):
        out = run_text([shutil.which("iw") or "/usr/sbin/iw", "dev", "wlan0", "link"])
        info = {}
        for line in out.splitlines():
            line = line.strip()
            for key, name in (("SSID:", "ssid"), ("signal:", "signal"), ("tx bitrate:", "bitrate"), ("freq:", "freq")):
                if line.startswith(key):
                    info[name] = line.split(":", 1)[1].strip()
        return info or None

    def services(self):
        names = ["aed-monitor", "aed-setup", "wifi-watchdog.timer", "tailscaled", "NetworkManager", "ssh"]
        out = run_text(["systemctl", "is-active"] + names).splitlines()
        return dict(zip(names, out)) if len(out) == len(names) else None

    def details(self, children, monitor_state):
        def build():
            d = {"now": self.snapshot(children, "sys")}
            d["disk"] = None
            try:
                u = shutil.disk_usage("/")
                d["disk"] = {"total_gb": round(u.total / 1e9, 1), "used_gb": round(u.used / 1e9, 1),
                             "free_gb": round(u.free / 1e9, 1), "used_pct": round(100.0 * u.used / u.total, 1)}
            except OSError:
                pass
            try:
                with open("/proc/uptime") as f:
                    d["uptime"] = float(f.read().split()[0])
            except (OSError, ValueError):
                d["uptime"] = None
            # slow-changing things are looked up rarely: opening this page must stay cheap
            d["throttled"] = self.cached("throttled", 10, self.throttled)
            d["wifi"] = self.cached("wifi", 10, self.wifi_link)
            d["addresses"] = self.cached("addr", 60, lambda: run_text(["hostname", "-I"]).split())
            d["tailscale"] = self.cached("ts", 60, lambda: run_text(["tailscale", "ip", "-4"]).split()[:1])
            d["services"] = self.cached("svc", 20, self.services)
            d["ntp_synced"] = self.cached("ntp", 120, lambda: {"yes": True, "no": False}.get(
                run_text(["timedatectl", "show", "-p", "NTPSynchronized", "--value"])))
            osname = ""
            try:
                with open("/etc/os-release") as f:
                    osname = dict(l.strip().split("=", 1) for l in f if "=" in l).get("PRETTY_NAME", "").strip('"')
            except OSError:
                pass
            try:
                import PIL
                pil = PIL.__version__
            except (ImportError, AttributeError):
                pil = ""
            d["software"] = {"os": osname, "kernel": os.uname().release if hasattr(os, "uname") else "",
                             "python": sys.version.split()[0], "pillow": pil, "host": socket.gethostname()}
            return d
        d = dict(self.cached("details", 8, build) or {})
        d["checks"] = health_checks(d, monitor_state)
        return d


def health_checks(d, ms):
    """Plain-language checks, worst first is decided by the page: [{name, level, text}]."""
    out = []

    def add(name, level, text):
        out.append({"name": name, "level": level, "text": text})
    now = d.get("now") or {}
    th = d.get("throttled")
    if th is not None:
        if th["raw"] & 0x1:
            add("Power supply", "critical", "Under-voltage right now: use a better power supply (5 V, 2.5 A) and a short cable.")
        elif th["raw"] & 0x10000:
            add("Power supply", "warning", "Under-voltage happened since the last start. Check the power supply and cable.")
        else:
            add("Power supply", "ok", "No power problems since the last start.")
    t = now.get("temp")
    if t is not None:
        add("Temperature", "critical" if t >= 80 else "warning" if t >= 70 else "ok",
            "%.1f °C%s" % (t, " (too hot: give it air)" if t >= 70 else ""))
    load, cores = (now.get("load") or [None])[0], now.get("cores") or 1
    if load is not None:
        r = load / cores
        add("CPU load", "critical" if r >= 3 else "warning" if r >= 1.5 else "ok",
            "Load %.2f on %d core%s%s" % (load, cores, "" if cores == 1 else "s",
                                          ": overloaded, the Pi cannot keep up" if r >= 3 else
                                          ": busy" if r >= 1.5 else ""))
    mem = now.get("mem")
    if mem:
        a = mem["avail_mb"]
        add("Memory", "critical" if a < 30 else "warning" if a < 60 else "ok",
            "%d MB free of %d MB%s" % (a, mem["total_mb"], ", swap %d MB in use" % mem["swap_used_mb"]
                                        if mem["swap_used_mb"] > 50 else ""))
    disk = d.get("disk")
    if disk:
        add("Storage", "critical" if disk["free_gb"] < 0.5 else "warning" if disk["free_gb"] < 2 else "ok",
            "%.1f GB free of %.1f GB" % (disk["free_gb"], disk["total_gb"]))
    dbm = now.get("wifi_dbm")
    if dbm is not None:
        add("Wi-Fi signal", "critical" if dbm < -80 else "warning" if dbm < -70 else "ok",
            "%d dBm%s" % (dbm, " (weak: move the Pi or the router closer)" if dbm < -70 else ""))
    fa, fps = ms.get("frame_age"), ms.get("fps")
    if fa is not None:
        if fa > 15:
            add("Camera", "critical", "No picture for %d s." % fa)
        elif ms.get("target_fps") and fps and fps < 0.8 * ms["target_fps"]:
            add("Camera", "warning", "%.1f fps, below the %g fps asked for: the Pi is too slow." % (fps, ms["target_fps"]))
        else:
            add("Camera", "ok", "%.1f fps" % fps if fps else "Picture is arriving.")
    sv = d.get("services")
    if sv:
        for unit, label, level in (("aed-monitor", "Monitor service", "critical"),
                                    ("aed-setup", "Wi-Fi setup mode", "warning"),
                                    ("wifi-watchdog.timer", "Wi-Fi watchdog", "warning")):
            ok = sv.get(unit) == "active"
            add(label, "ok" if ok else level, "Running" if ok else "Not running (%s)" % sv.get(unit))
    if d.get("ntp_synced") is not None:
        add("Clock", "ok" if d["ntp_synced"] else "warning",
            "Synchronised with the internet" if d["ntp_synced"] else "Not synchronised: times may be wrong until the Pi is online")
    return out


# --------------------------------------------------------------------------
# Monitor
# --------------------------------------------------------------------------
EXPIRY_STEPS = (90, 60, 30, 14, 7, 0)          # days left at which one alert is sent


def expiry_info(site, today=None):
    """Days left until the pads and the battery expire. Dates are YYYY-MM-DD (empty = not set)."""
    today = today or datetime.date.today()
    out = {}
    for item in ("pads", "battery"):
        raw = str(site.get(item + "_expiry") or "").strip()
        try:
            d = datetime.date.fromisoformat(raw)
        except ValueError:
            out[item] = {"date": "", "days": None, "level": "none"}
            continue
        days = (d - today).days
        out[item] = {"date": raw, "days": days,
                     "level": "critical" if days <= 0 else "warning" if days <= 90 else "ok"}
    return out


class SoundRing:
    """The last 90 seconds of microphone sound, so the monitor can look back at a moment where a beep was due."""

    def __init__(self, rate, secs=90):
        self.size, self.rate = rate * secs, rate
        self.buf = np.zeros(self.size, dtype=np.int16)
        self.total = 0

    def write(self, chunk):
        n = len(chunk)
        i = self.total % self.size
        if i + n <= self.size:
            self.buf[i:i + n] = chunk
        else:
            k = self.size - i
            self.buf[i:] = chunk[:k]
            self.buf[:n - k] = chunk[k:]
        self.total += n

    def get(self, s0, s1):
        """Samples s0..s1 as floats, or None when they are not (or no longer) stored."""
        if s0 < max(0, self.total - self.size) or s1 > self.total or s1 <= s0:
            return None
        return self.buf.take(np.arange(s0, s1), mode="wrap").astype(np.float64)


class BeepRhythm:
    """The AED beeps in a series at a steady beat (ours: every 10 s). After two beeps with a plausible gap the next
    beeps are due at known times, so the detector can look harder exactly there (and look back for earlier ones)."""

    def __init__(self):
        self.last = self.period = self.slot = None
        self.misses = 0

    def reset(self):
        self.last = self.period = self.slot = None
        self.misses = 0

    def accepted(self, a0):
        """A beep was accepted at audio time a0. Returns times at which earlier beeps of this series may be hidden."""
        if self.period and self.slot is not None:
            k = round((a0 - self.slot) / self.period)
            if -1 <= k <= 3 and abs(a0 - (self.slot + k * self.period)) <= 0.8:
                self.last, self.slot, self.misses = a0, a0 + self.period, 0     # on the beat: keep going
                return []
        back = []
        if self.last is not None and 4 <= a0 - self.last <= 15:                 # two beeps: the beat is known
            g = a0 - self.last
            self.period, self.slot, self.misses = g, a0 + g, 0
            back = [self.last - g * k for k in (1, 2, 3)]
        else:
            self.period = self.slot = None
        self.last = a0
        return back

    def due(self, tn):
        """The time of a beep that was due and has had time to be heard, else None."""
        if self.period and self.slot is not None and tn >= self.slot + 0.9:
            return self.slot
        return None

    def missed(self):
        self.misses += 1
        if self.misses > 3:                      # the series is over
            self.reset()
        else:
            self.slot += self.period


class DoorDebounce:
    """A door reading counts only after `need` identical reads in a row (ignores a bouncing contact or a bump)."""

    def __init__(self, need=2):
        self.need, self.pending, self.n, self.state = need, None, 0, None

    def feed(self, value):
        """Give one reading ('open' or 'closed'). Returns the new state when it changed, else None."""
        if value == self.pending:
            self.n += 1
        else:
            self.pending, self.n = value, 1
        if self.n >= self.need and value != self.state:
            self.state = value
            return value
        return None


class Monitor:
    def __init__(self, cfg_path, data_dir, demo=False):
        self.cfg_path, self.data_dir, self.demo = cfg_path, data_dir, demo
        self.snap_dir = os.path.join(data_dir, "snapshots")
        os.makedirs(self.snap_dir, exist_ok=True)
        self.cfg = self.load_config()
        self.store = Store(os.path.join(data_dir, "aedmon.db"))
        self.lock = threading.RLock()
        self.frames = queue.Queue(maxsize=30)      # every frame is analysed
        self.latest = None                         # newest Frame (live view)
        self.flash_frame = None                    # last frame with a flash
        self.frame_t, self.frame_hash, self.frame_count = 0.0, None, 0
        self.dropped = 0
        self.jpeg_cond = threading.Condition()
        self.jpeg, self.jpeg_id = None, 0
        self.fps = 0.0
        self.fps_hist = collections.deque(maxlen=60)   # one value per 5 s = the last 5 minutes
        self.cam_starts, self.cam_started_wall, self.cam_size = 0, 0.0, (0, 0)
        self.started, self.started_wall = mono(), time.time()
        self.analyze_alive = mono()
        self.cam_restart = threading.Event()
        self.audio_restart = threading.Event()
        self.audio_tap = None                      # open file: the audio loop also writes the raw sound there (beep learning)
        self.stream_lock = threading.Lock()
        self.web_off = threading.Event()         # set while the dashboard is switched off
        self.stream_clients = 0
        self.children = {}
        self.cam_kicked, self.cam_kicks = 0.0, 0
        self.probe = SysProbe(data_dir)
        self.web_ctl = None                        # set by WebControl when the dashboard is on request
        self.ready_cache, self.ready_cache_t = (None, None), -1e9
        self.updater = Updater(data_dir)
        self.alerter = Alerter(self)
        self._reset_detection()
        self.status, self.detail = "STARTING", STATUS["STARTING"][2]
        self.status_since, self.status_since_wall = mono(), time.time()
        self.cand, self.cand_since = "STARTING", mono()
        self.find_until, self.find_manual, self.find_acc = 0.0, False, None
        self.find_prev_roi, self.find_result, self.last_refind = None, "", -1e9
        self.beeps = collections.deque(maxlen=200)
        self.audio_rms, self.audio_tone = 0.0, None
        self.notices = {}
        self.door = {"state": None, "since": 0.0, "since_wall": 0.0, "last_open": None, "last_close": None}
        self.climate = {"t": None, "h": None, "dew": None, "ts": 0.0, "error": None, "min24": None, "max24": None}
        self.callstate = {"state": "idle", "since": 0.0, "pressed": False, "last": None, "last_ts": None}
        self.call_busy = threading.Lock()
        self.system = {}
        self.minute_mark = int(time.time() // 60)
        self.purge_day = None
        self.last_health = self.last_ping = -1e9
        self.zoll_dir = os.path.join(data_dir, "zoll")          # box.json and model.json from zolltrain.py
        self.zoll = {"box": None, "model": None, "cam": dict(zollwindow.DEFAULT_CAMERA), "problem": "",
                     "stamp": None, "checked": -1e9, "last": 0.0, "read": None, "label": None, "since": 0.0}
        self._zoll_reload(force=True)
        self.store.event("info", "STARTING", "Monitor started (v%s%s%s)" % (
            VERSION, ", demo" if demo else "", ", ZOLL AED Plus" if is_zoll(self.cfg) else ""))

    # ---- config ----
    def load_config(self):
        data = {}
        if os.path.exists(self.cfg_path):
            try:
                with open(self.cfg_path) as f:
                    data = json.load(f)
            except (OSError, ValueError) as e:
                log.error("config %s unreadable (%s), using defaults", self.cfg_path, e)
                try:
                    shutil.copy(self.cfg_path, self.cfg_path + ".broken")
                except OSError:
                    pass
        cfg = deep_merge(DEFAULT_CONFIG, data)
        if data.get("version") != 3:
            # settings from v2 were tuned for a steady light at 5 fps: start fresh
            cfg["camera"] = copy.deepcopy(DEFAULT_CONFIG["camera"])
            cfg["camera"]["flip"] = deep_merge(DEFAULT_CONFIG, data)["camera"]["flip"]
            cfg["detection"] = copy.deepcopy(DEFAULT_CONFIG["detection"])
        if cfg["aed"].get("profile") not in PROFILES:      # this repository is for ZOLL cabinets
            cfg["aed"]["profile"] = DEFAULT_CONFIG["aed"]["profile"]
        return cfg

    def save_config(self):
        tmp = self.cfg_path + ".tmp"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(dict(self.cfg, version=3), f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.cfg_path)
        except OSError as e:
            log.error("could not save config: %s", e)

    def update_config(self, incoming):
        with self.lock:
            old = self.cfg
            new = deep_merge(old, unmask(incoming, old))
            new["detection"]["roi"] = old["detection"]["roi"]   # box only via /api/roi
            new["camera"]["crop"] = old["camera"]["crop"]       # zoom only via /api/zoom
            if new["aed"].get("profile") not in PROFILES:
                new["aed"]["profile"] = old["aed"]["profile"]
            self.cfg = new
            self.save_config()
        if new["aed"] != old["aed"]:
            self.store.event("info", "CONFIG", "AED type changed to %s" % new["aed"]["profile"])
            self._zoll_reload(force=True)
        if new["camera"] != old["camera"] or new["aed"] != old["aed"] or new["zoll"]["fps"] != old["zoll"]["fps"]:
            self.cam_restart.set()
            with self.lock:
                self._reset_detection()
        if new["audio"] != old["audio"]:
            self.audio_restart.set()
        self.store.event("info", "CONFIG", "Settings changed")

    def set_roi(self, roi, why="Box adjusted by hand"):
        with self.lock:
            self.cfg["detection"]["roi"] = valid_roi(roi) if roi else None
            self.save_config()
            self._reset_detection()
            self.find_result = ""
        self.clear_notice("view")
        self.store.event("info", "BOX", "%s: %s" % (why, self.cfg["detection"]["roi"]))

    def zoom(self, zoom_in):
        """Digital zoom on the sensor around the box (more pixels on the light)."""
        with self.lock:
            crop = self.cfg["camera"]["crop"]
            roi = self.cfg["detection"]["roi"]
            if zoom_in:
                if not roi:
                    return False, "Set the box first."
                # box in sensor coordinates
                sx, sy = crop[0] + roi[0] * crop[2], crop[1] + roi[1] * crop[3]
                sw, sh = roi[2] * crop[2], roi[3] * crop[3]
                size = min(max(sw, sh) * 4, 1.0)
                size = max(size, 0.15)
                cx, cy = sx + sw / 2, sy + sh / 2
                nx, ny = min(max(cx - size / 2, 0), 1 - size), min(max(cy - size / 2, 0), 1 - size)
                new_crop = [round(nx, 4), round(ny, 4), round(size, 4), round(size, 4)]
                new_roi = [(sx - nx) / size, (sy - ny) / size, sw / size, sh / size]
            else:
                new_crop = [0.0, 0.0, 1.0, 1.0]
                new_roi = None
                if roi:
                    new_roi = [crop[0] + roi[0] * crop[2], crop[1] + roi[1] * crop[3],
                               roi[2] * crop[2], roi[3] * crop[3]]
            self.cfg["camera"]["crop"] = new_crop
        self.set_roi(new_roi, "Zoom %s" % ("in" if zoom_in else "out"))
        self.cam_restart.set()
        return True, ""

    def _reset_detection(self):
        self.samples = collections.deque()       # (t, kind) per frame
        self.flashes = collections.deque()       # (t_start, colour, duration)
        self.flash_on, self.flash_start, self.flash_votes = False, 0.0, {}
        self.run_colour, self.run_start, self.run_last = None, None, 0.0
        self.base = None
        self.roi_key, self.roi_idx = None, []
        self.light = None
        self.analysis_start = mono()
        self.view_ref, self.view_corr, self.view_bad_since = None, None, None
        self.view_mean = self.view_std = None
        self.view_frames = 0

    def stop_children(self):
        """Stop rpicam-vid / arecord so a restarted copy can use the camera."""
        for proc in list(self.children.values()):
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:
                pass

    def restart(self, delay=2.0):
        """Restart this program (after an update). Under systemd, exit and let it restart us."""
        def go():
            time.sleep(delay)
            log.info("restarting to load the new version")
            self.stop_children()
            logging.shutdown()
            if os.environ.get("INVOCATION_ID"):          # running as a systemd service
                os._exit(3)
            os.execv(sys.executable, [sys.executable] + sys.argv)
        threading.Thread(target=go, daemon=True).start()

    # ---- notices (problems that are not the AED status) ----
    def set_notice(self, key, level, title, detail, alert=True):
        with self.lock:
            new = key not in self.notices
            self.notices[key] = {"level": level, "title": title, "detail": detail,
                                 "since": self.notices.get(key, {}).get("since", time.time())}
        if new:
            log.warning("notice %s: %s - %s", key, title, detail)
            self.store.event(level, key.upper(), "%s. %s" % (title, detail))
            if alert:
                self.alerter.notice(key, level, title, detail)

    def clear_notice(self, key):
        with self.lock:
            gone = self.notices.pop(key, None)
        if gone:
            self.store.event("info", key.upper(), "Resolved: " + gone["title"])

    # ---- threads ----
    def start(self):
        for target, name in ((self._camera_loop, "camera"), (self._analyze_loop, "analyze"),
                             (self._jpeg_loop, "jpeg"), (self._tick_loop, "tick"),
                             (self._audio_loop, "audio"), (self._door_loop, "door"), (self._call_loop, "callbutton"),
                             (self._climate_loop, "climate")):
            threading.Thread(target=target, name=name, daemon=True).start()
        if not self.cfg["detection"]["roi"]:
            self.start_find(manual=True)
        c = self.cfg.get("central", {})
        if c.get("enabled") and c.get("url") and c.get("apikey"):
            try:
                import centralagent
                self.central = centralagent.CentralAgent(self, version=VERSION)
                self.central.start()
                log.info("central platform: reporting to %s", c["url"])
            except Exception:
                log.exception("central agent could not start")

    # ---- door sensor (magnetic reed switch on a GPIO pin) ----
    @staticmethod
    def _read_pin(gpio):
        """Level of a GPIO pin with its pull-up on: 'lo' or 'hi'; None when it cannot be read.
        Uses 'pinctrl' (part of Raspberry Pi OS), so no extra package is needed."""
        try:
            out = subprocess.run(["pinctrl", "get", str(gpio)], capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.search(r"\|\s*(hi|lo)\b", out)
        return m.group(1) if m else None

    def _door_loop(self):
        deb, errors, armed = DoorDebounce(2), 0, None
        while True:
            d = self.cfg.get("door", {})
            if not d.get("enabled"):
                if self.door["state"] is not None:
                    self.door.update(state=None, since=0.0, since_wall=0.0)
                    deb = DoorDebounce(2)
                    self.clear_notice("dooropen")
                    self.clear_notice("doorerr")
                armed = None
                time.sleep(5)
                continue
            gpio = int(d.get("gpio", 17))
            if gpio in (18, 19, 20, 21):
                self.set_notice("doorerr", "warning", "Door sensor pin clash",
                                "GPIO%d is used by the I2S microphone. Use another pin (default GPIO17, pin 11)." % gpio,
                                alert=False)
                time.sleep(10)
                continue
            if armed != gpio:                      # pull-up on: a closed switch pulls the pin to ground
                try:
                    subprocess.run(["pinctrl", "set", str(gpio), "ip", "pu"], capture_output=True, timeout=3)
                except (OSError, subprocess.SubprocessError):
                    pass
                armed = gpio
            lvl = self._read_pin(gpio)
            if lvl is None:
                errors += 1
                if errors >= 5:
                    self.set_notice("doorerr", "warning", "Door sensor cannot be read",
                                    "The 'pinctrl' tool did not answer for GPIO%d." % gpio, alert=False)
                time.sleep(2)
                continue
            errors = 0
            self.clear_notice("doorerr")
            closed = (lvl == "lo") != bool(d.get("invert"))
            changed = deb.feed("closed" if closed else "open")
            if changed:
                self._door_changed(changed)
            time.sleep(0.5)

    # ---- cabinet temperature and humidity (SHT4x / SHT3x on the I2C bus) ----
    def _demo_climate(self, now):
        """A slow day-night swing with a little noise, so the dashboard has something to show in demo mode."""
        phase = (now % 86400) / 86400 * 2 * math.pi
        t = 23.0 + 3.0 * math.sin(phase) + random.uniform(-0.1, 0.1)
        h = 52.0 - 8.0 * math.sin(phase) + random.uniform(-0.4, 0.4)
        return round(t, 2), round(h, 2)

    def _climate_loop(self):
        sensor, key, judge, judge_cfg, minute, mark, fails = None, None, None, None, climate.Minute(), None, 0
        recent = collections.deque(maxlen=2880)           # 24 h at 30 s: for the lowest and highest values
        backfilled = False
        while True:
            c = self.cfg.get("climate", {})
            if not c.get("enabled"):
                if self.climate["t"] is not None or self.climate["error"]:
                    self.climate.update(t=None, h=None, dew=None, ts=0.0, error=None, min24=None, max24=None)
                    for n in ("climateerr", "climatetemp", "climatehum", "climatedew"):
                        self.clear_notice(n)
                    sensor = judge = None
                    recent.clear()
                time.sleep(5)
                continue
            newkey = (c["sensor"], c["bus"], c["address"], c["gpio"], c["temp_offset"], c["hum_offset"])
            if c["sensor"] == "dht22" and c["gpio"] in (18, 19, 20, 21):
                self.set_notice("climateerr", "warning", "Climate sensor pin clash",
                                "GPIO%d is used by the I2S microphone. Use another pin (default GPIO22, pin 15)." % c["gpio"],
                                alert=False)
                time.sleep(10)
                continue
            if sensor is None or key != newkey:
                key = newkey
                if c["sensor"] == "dht22":
                    sensor = climate.DHT22Sensor(c["gpio"], 0, c["temp_offset"], c["hum_offset"])
                else:
                    sensor = climate.I2CSensor(c["sensor"], c["bus"], c["address"], c["temp_offset"], c["hum_offset"])
            if judge is None or judge_cfg != c:
                judge, judge_cfg = climate.Judge(c), copy.deepcopy(c)
            now = time.time()
            if self.demo and not backfilled:               # demo mode only: a day of history so the charts are not empty
                backfilled = True
                top = int(now // 60) * 60
                rows = []
                for i in range(1440, 0, -1):
                    t, h = self._demo_climate(top - i * 60)
                    rows.append((top - i * 60.0, t, t - 0.2, t + 0.2, h, h - 0.5, h + 0.5))
                self.store.climate_many(rows)
            try:
                t, h = self._demo_climate(now) if self.demo else sensor.read()
                fails = 0
                self.clear_notice("climateerr")
                recent.append((now, t, h))
                while recent and recent[0][0] < now - 86400:
                    recent.popleft()
                ts_ = [r[1] for r in recent]
                dew = climate.dew_point(t, h)
                self.climate.update(t=t, h=h, dew=None if dew is None else round(dew, 1), ts=now, error=None,
                                    min24=min(ts_), max24=max(ts_))
                if mark is None:
                    mark = int(now // 60)
                if int(now // 60) != mark:                 # a new minute: store the one that just ended
                    row = minute.result()
                    if row:
                        self.store.climate_minute(mark * 60.0, row)
                    minute.reset()
                    mark = int(now // 60)
                minute.add(t, h)
                for k, v in judge.check(now, t, h).items():
                    if v:
                        self.set_notice(k, v[0], v[1], v[2])
                    else:
                        self.clear_notice(k)
            except climate.ClimateError as e:
                fails += 1
                self.climate["error"] = str(e)
                if fails >= 5:                              # a few lost readings are normal; a lasting loss is a problem
                    self.set_notice("climateerr", "warning", "Temperature sensor not working", str(e), alert=False)
            except Exception:
                log.exception("climate loop")
            time.sleep(max(5, int(c.get("interval", 30))))

    # ---- emergency call button: hold to call the company's own team (never an emergency number) ----
    def _call_loop(self):
        det, errors, armed, hold = None, 0, None, None
        while True:
            c = self.cfg.get("call", {})
            if not c.get("enabled"):
                self.callstate["pressed"] = False
                if self.callstate["state"] == "idle":
                    self.callstate["state"] = "off"
                self.clear_notice("callerr")
                armed = det = None
                time.sleep(5)
                continue
            if self.callstate["state"] == "off":
                self.callstate["state"] = "idle"
            gpio = int(c.get("gpio", 27))
            if gpio in (18, 19, 20, 21):
                self.set_notice("callerr", "warning", "Call button pin clash",
                                "GPIO%d is used by the I2S microphone. Use another pin (default GPIO27, pin 13)." % gpio,
                                alert=False)
                time.sleep(10)
                continue
            hold_s = float(c.get("hold_seconds", 3))
            if armed != gpio or det is None or hold != hold_s:
                try:
                    subprocess.run(["pinctrl", "set", str(gpio), "ip", "pu"], capture_output=True, timeout=3)
                except (OSError, subprocess.SubprocessError):
                    pass
                armed, hold, det = gpio, hold_s, callflow.HoldDetector(hold_s, need=2)
            lvl = self._read_pin(gpio)
            if lvl is None:
                errors += 1
                if errors >= 5:
                    self.set_notice("callerr", "warning", "Call button cannot be read",
                                    "The 'pinctrl' tool did not answer for GPIO%d." % gpio, alert=False)
                time.sleep(2)
                continue
            errors = 0
            self.clear_notice("callerr")
            self.callstate["pressed"] = (lvl == "lo")      # pull-up on: a pressed button pulls the pin to ground
            for ev in det.feed(lvl == "lo", time.monotonic()):
                if ev == "down":
                    self.store.event("info", "CALL_BUTTON", "Call button pressed (hold %g s to call)." % hold_s)
                elif ev == "short":
                    self.store.event("info", "CALL_BUTTON", "Call button released too early. Hold it for %g s." % hold_s)
                elif ev == "hold":
                    self._start_call()
            time.sleep(0.2)

    def _start_call(self):
        if not self.call_busy.acquire(blocking=False):
            self.store.event("info", "CALL_BUTTON", "Call button held, but a call is already in progress.")
            return
        threading.Thread(target=self._call_run, name="callrun", daemon=True).start()

    def _call_run(self):
        c = self.cfg.get("call", {})
        contacts = list(c.get("list", []))
        cs = self.callstate
        cs.update(state="calling", since=time.time())
        self.set_notice("callbutton", "warning", "Call button pressed",
                        "Calling the team now (%d contact%s)." % (len(contacts), "" if len(contacts) == 1 else "s"))
        drv, result = None, "error"
        try:
            drv = baresip_ctl.Baresip()
            drv.open()
        except (OSError, ConnectionError) as e:
            self.store.event("critical", "CALL_REFUSED", "The call system (baresip) is not running: %s" % e)
            self.set_notice("callerr", "critical", "Calls are not working",
                            "The call button was held but baresip is not running, so nobody could be called.")
            drv = None
        try:
            if drv:
                self.clear_notice("callerr")
                seq = callflow.CallSequencer(drv, self.store.event)
                result = seq.run(contacts, int(c.get("ring_seconds", 30)))
        except Exception:
            log.exception("call sequence failed")
            self.store.event("critical", "CALL_REFUSED", "The call sequence failed. See the monitor log.")
        finally:
            if drv:
                drv.close()
            cs.update(state="idle", last={"answered": "Answered", "nobody": "Nobody answered", "none": "No contacts",
                                          "error": "Failed"}.get(result, result), last_ts=time.time())
            if result == "nobody":
                self.set_notice("callnoanswer", "critical", "Nobody answered the call button",
                                "Every contact on the call list was tried. Check the cabinet.")
            else:
                self.clear_notice("callnoanswer")
            self.clear_notice("callbutton")
            self.call_busy.release()

    def _door_changed(self, new):
        wall = time.time()
        first = self.door["state"] is None
        self.door["state"], self.door["since"], self.door["since_wall"] = new, mono(), wall
        self.door["last_open" if new == "open" else "last_close"] = wall
        if first:
            log.info("door sensor started: door is %s", new)
            self.store.event("info", "DOOR_STATE", "Door sensor started: the door is %s." % new)
            return
        log.info("door %s", new)
        self.store.event("info", "DOOR_OPEN" if new == "open" else "DOOR_CLOSED",
                         "Cabinet door opened." if new == "open" else "Cabinet door closed.")
        if new == "closed":
            self.clear_notice("dooropen")

    def _door_check(self, now):
        """Once a second: warn when the door has been open longer than the set time."""
        d = self.cfg.get("door", {})
        if d.get("enabled") and self.door["state"] == "open":
            if now - self.door["since"] >= d.get("open_alert_minutes", 5) * 60:
                self.set_notice("dooropen", "warning", "Cabinet door left open",
                                "The door has been open since %s." % time.strftime("%H:%M", time.localtime(self.door["since_wall"])))

    def _camera_cmd(self):
        c = dict(self.cfg["camera"])
        if is_zoll(self.cfg):            # the same picture the rule was learned from (zolltrain.py), a few frames a second
            z = self.zoll["cam"]
            c.update(width=int(z["width"]), height=int(z["height"]), ev=z["ev"], fps=self.cfg["zoll"]["fps"], format="yuv")
        w, h = c["width"] - c["width"] % 64, c["height"] - c["height"] % 16   # no row padding
        cmd = ["rpicam-vid", "-t", "0", "-n", "--width", str(w), "--height", str(h),
               "--framerate", str(c["fps"]), "--ev", str(c["ev"]), "-o", "-"]
        cmd += ["--codec", "yuv420"] if c["format"] == "yuv" else ["--codec", "mjpeg", "--quality", str(c["quality"])]
        if c["shutter"]:
            cmd += ["--shutter", str(c["shutter"])]
        if c["flip"]:
            cmd += ["--hflip", "--vflip"]
        if c["crop"] != [0.0, 0.0, 1.0, 1.0]:
            cmd += ["--roi", ",".join("%.4f" % v for v in c["crop"])]
        return cmd, w, h

    def _camera_loop(self):
        backoff = 2
        while True:
            self.cam_restart.clear()
            stop = self.cam_restart
            proc = None
            try:
                self.cam_starts += 1
                self.cam_started_wall = time.time()
                if self.demo:
                    source = demo_frames(stop, self.cfg["camera"]["fps"])
                    self.cam_size = (self.cfg["camera"]["width"], self.cfg["camera"]["height"])
                else:
                    cmd, w, h = self._camera_cmd()
                    self.cam_size = (w, h)
                    log.info("camera: %s", " ".join(cmd))
                    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                            bufsize=1 << 20)
                    self.children["camera"] = proc
                    source = (yuv_frames(proc.stdout, w, h, stop) if "yuv420" in cmd
                              else mjpeg_frames(proc.stdout, stop))
                n, t0 = 0, mono()
                for f in source:
                    now = f.t
                    hsh = hash(f.y[::97])
                    self.latest = f
                    if hsh != self.frame_hash:          # identical picture = frozen camera
                        self.frame_hash, self.frame_t = hsh, now
                    try:
                        self.frames.put_nowait(f)
                    except queue.Full:                  # analysis too slow: drop the oldest
                        try:
                            self.frames.get_nowait()
                        except queue.Empty:
                            pass
                        self.frames.put_nowait(f)
                        self.dropped += 1
                    n += 1
                    if now - t0 >= 5:
                        self.fps, n, t0 = round(n / (now - t0), 1), 0, now
                        self.fps_hist.append(self.fps)
                    backoff = 2
                    if stop.is_set():
                        break
                if proc and not stop.is_set():
                    err = proc.stderr.read(3000).decode(errors="replace").strip().splitlines()
                    log.warning("camera stopped: %s", err[-1] if err else "no output")
            except FileNotFoundError:
                log.error("rpicam-vid not found - install rpicam-apps")
            except Exception:
                log.exception("camera loop error")
            finally:
                if proc:
                    proc.kill()
                    proc.wait()
            if not stop.is_set():
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)

    def _jpeg_loop(self):
        """Encode the live view (up to 5 fps, flashes first), only while someone watches it.
        Snapshots and alerts encode their own picture, so nothing is lost when nobody watches."""
        last_t, last_flash = 0.0, None
        while True:
            if self.stream_clients <= 0:
                time.sleep(0.5)
                continue
            time.sleep(0.05)
            f, fl = self.latest, self.flash_frame
            if f is None:
                continue
            now = mono()
            show_flash = fl is not None and fl is not last_flash
            if not (show_flash or now - last_t >= 0.2):
                continue
            if show_flash:
                f, last_flash = fl, fl
            try:
                j = frame_to_jpeg(f, self.cfg["camera"]["quality"])
            except Exception:
                log.exception("jpeg encode")
                continue
            last_t = now
            with self.jpeg_cond:
                self.jpeg, self.jpeg_id = j, self.jpeg_id + 1
                self.jpeg_cond.notify_all()

    def _analyze_loop(self):
        while True:
            self.analyze_alive = mono()
            try:
                f = self.frames.get(timeout=2)
            except queue.Empty:
                continue
            try:
                self._analyze(f)
            except Exception:
                log.exception("analysis error")

    # ---- per-frame analysis: brightness jump inside the box + its colour ----
    def _roi_index(self, roi, w, h):
        key = (tuple(roi), w, h)
        if key != self.roi_key:
            cw, ch = w // 2, h // 2
            bx0, by0 = int(roi[0] * cw), int(roi[1] * ch)
            bx1 = min(max(bx0 + 1, int((roi[0] + roi[2]) * cw)), cw)
            by1 = min(max(by0 + 1, int((roi[1] + roi[3]) * ch)), ch)
            step = 1
            while ((bx1 - bx0) // step) * ((by1 - by0) // step) > 900:
                step += 1
            self.roi_idx = [(by * cw + bx, 2 * by * w + 2 * bx)
                            for by in range(by0, by1, step) for bx in range(bx0, bx1, step)]
            self.roi_key, self.base = key, None
        return self.roi_idx

    def _analyze(self, f):
        with self.lock:
            d = copy.deepcopy(self.cfg["detection"])
            finding = self.find_until > 0
        self.frame_count += 1
        if is_zoll(self.cfg):
            self._zoll_analyze(f)
            return
        if finding:
            self._find_step(f, d)
            if self.find_manual:
                return
        if self.frame_count % 25 == 0:
            self._view_check(f)
        roi = d["roi"]
        if not roi:
            return
        idx = self._roi_index(roi, f.w, f.h)
        n = len(idx)
        if not n:
            return
        Y, U, V = f.y, f.u, f.v
        base = self.base
        first = base is None
        if first:
            base = self.base = [float(Y[li]) for _, li in idx]
        delta, ms, mb = d["flash_delta"], d["min_sat"], d["min_bright"]
        min_chroma = ms * mb / 2.12      # below this |u|+|v| no pixel can reach LED colour
        lit = lit_r = lit_g = lit_w = abs_r = abs_g = white = 0
        ysum = 0
        for k, (ci, li) in enumerate(idx):
            yv = Y[li]
            if Y[li + 1] > yv:
                yv = Y[li + 1]
            ysum += yv
            u, v = U[ci] - 128, V[ci] - 128
            c = abs(u) + abs(v)
            if yv < 235 and (c < min_chroma or yv + 1.78 * c < mb):
                col = None                   # cheap reject: most pixels are dark or grey
            else:
                col = pixel_colour(yv, u, v, ms, mb)
            if col == "R":
                abs_r += 1
            elif col == "G":
                abs_g += 1
            elif col == "W":
                white += 1
            b = base[k]
            if yv - b >= delta or (yv >= 235 and b < 200):
                lit += 1
                if col == "R":
                    lit_r += 1
                elif col == "G":
                    lit_g += 1
                elif col == "W":
                    lit_w += 1
        need = max(2, d["min_frac"] * n)
        # a real LED flash brightens pixels to LED red/green or white-hot; a hand, a shadow,
        # the cabinet door or the room light only changes brightness without LED colour
        coloured = lit_r + lit_g + lit_w
        flash = lit >= need and coloured >= max(1, 0.25 * need) and not first
        if lit >= need and not flash:
            for k, (ci, li) in enumerate(idx):       # lighting changed: follow it quickly
                base[k] += (Y[li] - base[k]) * 0.3
        if flash:
            kind = "R" if lit_r > lit_g and lit_r >= 1 else "G" if lit_g >= 1 else "U"
        elif abs_r >= need and abs_r >= abs_g:
            kind = "r"                        # lit red without a jump (was already on)
        elif abs_g >= need:
            kind = "g"
        elif white > 0.5 * n:
            kind = "W"
        else:
            kind = "D"
        if not flash and self.frame_count % 4 == 0:   # slowly follow the "off" picture
            for k, (ci, li) in enumerate(idx):
                base[k] += (Y[li] - base[k]) * 0.185      # = 4 steps of 0.05
        t = f.t
        with self.lock:
            if self.cfg["detection"]["roi"] != roi:
                return
            self.light = {"kind": kind, "lit": round(lit / n, 3), "red": round(abs_r / n, 3),
                          "green": round(abs_g / n, 3), "bright": round(ysum / n)}
            self.samples.append((t, kind))
            while self.samples and t - self.samples[0][0] > 120:
                self.samples.popleft()
            # group flash frames into flash events
            if flash:
                if not self.flash_on:
                    self.flash_on, self.flash_start, self.flash_votes = True, t, {}
                self.flash_votes[kind] = self.flash_votes.get(kind, 0) + 1
                self.flash_frame = f
            elif self.flash_on:
                self.flash_on = False
                dur = t - self.flash_start
                v = self.flash_votes
                colour = ("R" if v.get("R", 0) >= max(v.get("G", 0), 1) else
                          "G" if v.get("G", 0) >= 1 else "U")
                if dur < d["steady_seconds"]:
                    self.flashes.append((self.flash_start, colour, round(dur, 3)))
                    log.debug("flash %s %.0f ms", colour, dur * 1000)
            while self.flashes and t - self.flashes[0][0] > 300:
                self.flashes.popleft()
            # continuous light (steady) tracking: flash frames or already-lit frames
            col = {"R": "R", "r": "R", "G": "G", "g": "G"}.get(kind)
            if col:
                if self.run_colour != col or t - self.run_last > 0.5:
                    self.run_colour, self.run_start = col, t
                self.run_last = t
            elif t - self.run_last > 0.5:
                self.run_colour, self.run_start = None, None

    def target_fps(self):
        return self.cfg["zoll"]["fps"] if is_zoll(self.cfg) else self.cfg["camera"]["fps"]

    # ---- ZOLL AED Plus: read the status window (green tick / red X) about once a second ----
    def _zoll_reload(self, force=False):
        """Load box.json and model.json from data/zoll (again when zolltrain.py has written new ones)."""
        now = mono()
        if not force and now - self.zoll["checked"] < 30:
            return
        self.zoll["checked"] = now
        st = zollwindow.stamp(self.zoll_dir)
        if not force and st == self.zoll["stamp"]:
            return
        box, model, cam, problem = zollwindow.load(self.zoll_dir)
        cam_changed = cam != self.zoll["cam"]
        with self.lock:
            self.zoll.update(stamp=st, box=box, model=model, cam=cam, problem=problem, read=None, label=None, since=0.0)
        if is_zoll(self.cfg):
            if model:
                log.info("ZOLL rule loaded: box %s, learned from %s", box, model.get("counts"))
                if not force:
                    self.store.event("info", "CONFIG", "New ZOLL camera rule loaded (learned from %s)" % ", ".join(
                        "%s %s" % kv for kv in (model.get("counts") or {}).items()))
            else:
                log.warning("ZOLL profile: %s", problem)
            if cam_changed and not force:
                self.cam_restart.set()

    def _zoll_analyze(self, f):
        z = self.zoll
        if f.t - z["last"] < 0.9 or not z["model"]:
            return
        z["last"] = f.t
        try:
            img = zollwindow.crop_yuv(f.y, f.u, f.v, f.w, f.h, z["box"])
            feats = zollwindow.features(img)
            label, conf = zollwindow.classify(z["model"], feats)
        except Exception:
            log.exception("ZOLL window reading")
            return
        with self.lock:
            z["read"] = {"label": label, "conf": conf, "t": f.t, **feats}
            if label != z["label"]:
                z["label"], z["since"] = label, f.t
            self.light = {"kind": label, "lit": 0, "red": feats["red"], "green": feats["green"],
                          "bright": round(feats["bright"] * 255)}

    def _evaluate_zoll(self, now):
        z, c = self.zoll, self.cfg["zoll"]
        if not z["model"]:
            return "NO_ROI", z["problem"] or STATUS_ZOLL["NO_ROI"][2]
        r = z["read"]
        if not r or now - r["t"] > 15:
            return "STARTING", "Reading the status window..."
        held = now - z["since"]
        lab = z["label"]
        beeps = self.beeps_in(now) if self.cfg["audio"]["enabled"] else 0
        if lab == "x" and held >= c["x_seconds"]:
            return "ATTENTION", "Red X in the status window for %s.%s" % (
                fmt_dur(held), " %d beeps heard: probably low batteries." % beeps if beeps else "")
        if beeps >= self.cfg["audio"]["beeps_for_alert"]:
            return "BEEPING", "%d beeps in the last 2 minutes." % beeps
        if lab == "tick" and held >= c["tick_seconds"]:
            return "READY", "Green tick in the status window (read with confidence %.2f)." % r["conf"]
        if lab in ("blank", "unclear") and held >= c["unclear_seconds"]:
            why = ("The window looks covered or empty" if lab == "blank" else
                   "The picture of the window matches nothing the camera was taught")
            return "UNCLEAR", "%s for %s (green %.0f %%, red %.0f %%, brightness %.0f %%)." % (
                why, fmt_dur(held), r["green"] * 100, r["red"] * 100, r["bright"] * 100)
        if self.status in ("STARTING", "NO_ROI", "CAMERA_ERROR", "FINDING"):
            return "STARTING", "Reading the status window: %s for %s so far..." % (lab, fmt_dur(held))
        return self.status, self.detail       # a new reading has not held long enough yet: keep the status

    # ---- camera view watch: covered, moved, too dark ----
    def _view_check(self, f):
        th = Image.frombytes("L", (f.w, f.h), f.y).resize((32, 24)).tobytes()
        n = len(th)
        mean = sum(th) / n
        std = math.sqrt(sum((v - mean) ** 2 for v in th) / n)
        with self.lock:
            self.view_mean, self.view_std = mean, std
            if self.view_ref is None:
                if self.cfg["detection"]["roi"] and mono() - self.analysis_start > 3:
                    self.view_ref = (th, mean, std)
                return
            ref, rm, rs = self.view_ref
            corr = None
            if mean >= 25 and rm >= 25 and std >= 4 and rs >= 4:
                corr = sum((a - mean) * (b - rm) for a, b in zip(th, ref)) / (n * std * rs)
            self.view_corr = corr
            if corr is not None and corr < 0.6:
                self.view_bad_since = self.view_bad_since or f.t
            else:
                self.view_bad_since = None

    def rebase_view(self):
        with self.lock:
            self.view_ref, self.view_bad_since = None, None
        self.clear_notice("view")

    # ---- auto-find: the small area that flashes (jumps in brightness) ----
    GW, GH = 128, 96

    def start_find(self, manual=True, seconds=None):
        if is_zoll(self.cfg):            # no flash to find: the ZOLL box comes from zolltrain.py find
            return False
        with self.lock:
            if self.find_until:
                return False
            secs = seconds or self.cfg["detection"]["find_seconds"]
            self.find_until, self.find_manual = mono() + secs, manual
            self.find_prev_roi = self.cfg["detection"]["roi"]
            self.find_acc = None
            if manual:
                self.find_result = ""
        log.info("auto-find started (%ss, %s)", secs, "manual" if manual else "automatic")
        return True

    def _find_step(self, f, d):
        # The whole picture is shrunk to a GW x GH grid of cell averages and compared with
        # its "off" picture by Pillow (C code); Python only looks at the few cells that jumped.
        GW, GH = self.GW, self.GH
        size = GW * GH
        delta, ms, mb = d["flash_delta"], d["min_sat"], d["min_bright"]
        g = Image.frombytes("L", (f.w, f.h), f.y).resize((GW, GH), Image.BOX)
        acc = self.find_acc
        if acc is None or acc["size"] != (f.w, f.h):
            level = lambda n: Image.new("L", (GW, GH), n)
            acc = self.find_acc = {
                "size": (f.w, f.h), "n": 0, "cn": 0, "base": g, "prev": set(),
                "spk": [0] * size, "ons": [0] * size, "col": [0] * size,
                "234": level(234), "200": level(200), "mb": level(mb - 1)}
            return
        base = acc["base"]
        # masks are "non-zero where true": a - b - (k - 1) > 0  <=>  a - b >= k
        jumped = ImageChops.lighter(          # brighter by delta, or newly white-hot
            ImageChops.subtract(g, base, 1.0, 1 - delta),
            ImageChops.darker(ImageChops.subtract(g, acc["234"]),
                              ImageChops.subtract(acc["200"], base)))
        cand = self._cells(jumped)
        sample = acc["n"] % 3 == 0            # steadily lit red/green cells (sampled)
        bright = self._cells(ImageChops.subtract(g, acc["mb"])) if sample else []
        if cand or bright:                    # colour is only needed for these few cells
            cs = (f.w // 2, f.h // 2)
            u = Image.frombytes("L", cs, f.u).resize((GW, GH), Image.BOX).tobytes()
            v = Image.frombytes("L", cs, f.v).resize((GW, GH), Image.BOX).tobytes()
            gb = g.tobytes()
        hits = set()
        if len(cand) < 0.25 * size:           # more = room light or a hand, not a status flash
            for i in cand:
                if pixel_colour(gb[i], u[i] - 128, v[i] - 128, ms, mb) is not None:
                    hits.add(i)
        spk, ons, prev = acc["spk"], acc["ons"], acc["prev"]
        for i in hits:
            spk[i] += 1
            if i not in prev:
                ons[i] += 1
        acc["prev"] = hits
        if sample and len(bright) < 0.25 * size:
            acc["cn"] += 1
            col = acc["col"]
            for i in bright:
                if pixel_colour(gb[i], u[i] - 128, v[i] - 128, ms, mb) in ("R", "G"):
                    col[i] += 1
        follow = Image.blend(base, g, 0.1)    # follow the "off" picture, except where it flashed
        if hits:
            mask = bytearray(size)
            for i in hits:
                mask[i] = 255
            follow = Image.composite(base, follow, Image.frombytes("L", (GW, GH), bytes(mask)))
        acc["base"] = follow
        acc["n"] += 1
        if f.t >= self.find_until:
            roi, how = self._find_finish(acc)
            with self.lock:
                manual, prev = self.find_manual, self.find_prev_roi
                self.find_until, self.find_manual = 0, False
            if roi:
                moved = not prev or abs(roi[0] - prev[0]) + abs(roi[1] - prev[1]) > 0.05
                self.set_roi(roi, "Light found (%s)" % how)
                self.find_result = "Light found (%s)." % how
                if not manual and moved:
                    self.set_notice("moved", "warning", "Box moved automatically",
                                    "The status light was found at a new position (%s). "
                                    "The AED or camera was probably moved. Please check." % how)
            else:
                self.find_result = ("No flashing light found. Check that the status window is in the "
                                    "picture and in focus, or adjust the box by hand.")
                if manual:
                    self.store.event("warning", "FINDING", self.find_result)
            log.info("auto-find: %s roi=%s", self.find_result if roi or manual else "nothing found", roi)

    def _cells(self, mask):
        """Grid indices of the set cells of a 0/255 mask (only its bounding box is scanned)."""
        box = mask.getbbox()
        if not box:
            return []
        x0, y0, x1, y1 = box
        w = x1 - x0
        return [(y0 + k // w) * self.GW + x0 + k % w
                for k, m in enumerate(mask.crop(box).tobytes()) if m]

    def _grow(self, grid, thresh):
        GW, GH = self.GW, self.GH
        peak = max(grid)
        start = grid.index(peak)
        seen, todo = {start}, [start]
        while todo:
            i = todo.pop()
            x, y = i % GW, i // GW
            for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                j = ny * GW + nx
                if 0 <= nx < GW and 0 <= ny < GH and j not in seen and grid[j] >= thresh:
                    seen.add(j)
                    todo.append(j)
        xs = [i % GW for i in seen]
        ys = [i // GW for i in seen]
        return min(xs), min(ys), max(xs), max(ys)

    def _find_finish(self, acc):
        GW, GH = self.GW, self.GH
        n = acc["n"]
        if n < 10:
            return None, ""
        prev = self.find_prev_roi
        cx = cy = None
        if prev:
            cx, cy = (prev[0] + prev[2] / 2) * GW, (prev[1] + prev[3] / 2) * GH
        # 1) cells that flashed repeatedly (a status flash every few seconds)
        score = []
        secs = self.cfg["detection"]["find_seconds"]
        lo, hi = (2, 1e9) if self.find_manual else (3, max(8, 0.5 * secs))   # automatic: stricter
        for i in range(GW * GH):
            s = 0.0
            if lo <= acc["ons"][i] <= hi and acc["spk"][i] <= 0.5 * n:    # flashes, not a moving object
                s = acc["ons"][i]
                if cx is not None and math.hypot(i % GW - cx, i // GW - cy) <= GW / 6:
                    s *= 1.5
            score.append(s)
        how = None
        if max(score) > 0:
            x0, y0, x1, y1 = self._grow(score, 1)
            how = "flashing status light"
        else:
            # 2) a steadily lit red/green light (steady red = service, steady green = on)
            need = max(1, 0.6 * acc["cn"])
            colr = [c if c >= need else 0 for c in acc["col"]]
            if max(colr) > 0:
                x0, y0, x1, y1 = self._grow(colr, need)
                how = "steady coloured light"
        if not how:
            return None, ""
        if (x1 - x0) > GW * 0.4 or (y1 - y0) > GH * 0.4:     # too big to be a status window
            return None, ""
        pad = 2
        x0, y0 = max(x0 - pad, 0), max(y0 - pad, 0)
        x1, y1 = min(x1 + pad, GW - 1), min(y1 + pad, GH - 1)
        return valid_roi([x0 / GW, y0 / GH, (x1 - x0 + 1) / GW, (y1 - y0 + 1) / GH]), how

    # ---- audio (optional beep detection with the Goertzel algorithm) ----
    def _audio_loop(self):
        while True:
            self.audio_restart.clear()
            a = dict(self.cfg["audio"])
            if not a["enabled"]:
                self.audio_restart.wait(5)
                continue
            rate, n = 8000, (400 if np else 800)
            win = n / rate                      # length of one analysed slice (50 ms)
            hop = n // 2 if np else n           # numpy: a new slice every 25 ms (50% overlap), so a 0.1 s chirp
            hop_s = hop / rate                  # always lies completely inside at least one slice
            hann = np.hanning(n) if np else None
            lo, hi = sorted((a["freq_min"], a["freq_max"]))
            freqs = list(range(lo, hi + 1, 250)) or [2000]
            coefs = [(f, 2 * math.cos(2 * math.pi * f / rate)) for f in freqs]
            cmd = ["arecord", "-q", "-D", a["device"], "-f", "S16_LE", "-r", str(rate),
                   "-c", "1", "-t", "raw"]
            proc = None
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self.children["audio"] = proc
                was_on = False
                cur = None          # the beep being measured: [start, last_on_end, rms, ratio, freq, x]
                off_windows = 0
                last_beep_t = None
                rhythm = BeepRhythm()               # the beat of the series (ours: every 10 s)
                recent = collections.deque(maxlen=30)   # audio times of accepted beeps (no beep is stored twice)
                ring = SoundRing(rate) if np else None
                floor = None        # slow average of the microphone's own loudness (rms)
                bg = None           # slow average of the band spectrum = the microphone's own noise
                self.clear_notice("mic")
                prev, tn = None, 0.0            # previous half slice, and the audio clock (seconds of sound read)
                while not self.audio_restart.is_set():
                    raw = proc.stdout.read(2 * hop)
                    if len(raw) < 2 * hop:
                        self.set_notice("mic", "warning", "Microphone stopped",
                                        "No sound from device '%s'. Check the USB microphone." % a["device"])
                        break
                    tn += hop_s
                    tap = self.audio_tap
                    if tap is not None:
                        try:
                            tap.write(raw)
                        except (OSError, ValueError):     # closed or disk full: stop copying
                            self.audio_tap = None
                    if np:
                        fresh = np.frombuffer(raw, dtype="<i2")
                        ring.write(fresh)
                        if prev is None:
                            prev = fresh
                            continue
                        x = np.concatenate((prev, fresh)).astype(np.float64)
                        prev = fresh
                        x -= x.mean()
                        energy = float(x @ x)
                    else:
                        x = struct.unpack("<%dh" % n, raw)
                        mean = sum(x) / n
                        x = [v - mean for v in x]
                        energy = sum(v * v for v in x)
                    rms = math.sqrt(energy / n)
                    on, tone = False, None
                    if np:
                        # Chirp = a narrow spectral peak that stands well above the microphone's own
                        # noise at that pitch (measured: noise floor rms >10000, chirp 2100 -> 3200 Hz, 0.1 s).
                        if rms > 0:
                            sp = np.abs(np.fft.rfft(x * hann)) ** 2
                            k0, k1 = int(lo * n / rate), int(hi * n / rate) + 1
                            band = sp[k0:k1]
                            if bg is None or len(bg) != len(band):
                                bg = band.copy()
                            k = int(np.argmax(band))
                            a0, a1 = max(k - 2, 0), k + 3
                            ratio = float(band[a0:a1].sum() / (bg[a0:a1].sum() + 1e-9))
                            bf = int(round((k0 + k) * rate / n))
                            tone = (bf, round(ratio, 1))
                            if floor is None:
                                floor = rms
                            # candidate window; the whole beep is judged at its end. A real chirp is also much
                            # louder than the noise floor (ours: 19000 against 1200; false beeps were 900-1600).
                            on = (ratio >= 0.7 * a.get("snr", 6) and rms >= a.get("loud_x", 3) * floor
                                  and rms >= a.get("min_rms", 0))      # absolute minimum: a very quiet microphone must not turn tiny blips into beeps
                            if not on:
                                floor = 0.9975 * floor + 0.0025 * rms
                            if not on:
                                bg = 0.985 * bg + 0.015 * band    # learn the noise only when no chirp
                    elif rms >= a["min_rms"]:
                        best, bf = 0.0, 0
                        for fq, c in coefs:
                            s1 = s2 = 0.0
                            for v in x:
                                s1, s2 = v + c * s1 - s2, s1
                            p = s1 * s1 + s2 * s2 - c * s1 * s2
                            if p > best:
                                best, bf = p, fq
                        ratio = best / (energy * n / 2) if energy else 0
                        tone = (bf, round(ratio, 2))
                        on = ratio >= a["tone_ratio"]
                    t_now = mono()
                    if on and not was_on and not np:
                        self.beeps.append(t_now)
                    if on:
                        off_windows = 0
                        if cur is None:
                            cur = {"t0": t_now - win, "wall": time.time() - win, "rms": 0.0, "a0": tn - win,
                                   "ratio": 0.0, "freq": 0, "x": None, "f0": tone[0], "pk": [],
                                   "snr": a.get("snr", 6), "sweep": a.get("sweep", 400),
                                   "max_len": a.get("max_len", 0.6)}
                        cur["t1"], cur["a1"], cur["f1"] = t_now, tn, tone[0]
                        cur["pk"].append(tone[0])
                        if tone[1] >= cur["ratio"]:
                            cur["rms"], cur["ratio"], cur["freq"], cur["x"] = rms, tone[1], tone[0], x
                    elif cur is not None:
                        off_windows += 1
                        if off_windows * hop_s >= 0.2:    # 0.2 s of quiet ends the beep
                            if self._log_beep(cur, last_beep_t, rate):
                                last_beep_t = cur["a0"]
                                recent.append(cur["a0"])
                                if np:
                                    self.beeps.append(cur["t0"])
                                    for tb in rhythm.accepted(cur["a0"]):       # earlier beeps of this series?
                                        ev = self._rescan(ring, tb, rate, a, bg, floor, lo, hi, hann)
                                        if ev and not any(abs(ev["a0"] - r_) < 0.6 for r_ in recent):
                                            self._found(ev, tn, None, rate, "backfill")
                                            recent.append(ev["a0"])
                            cur, off_windows = None, 0
                    if np and rhythm.period:                # a beep was due by the beat: look again, more closely
                        slot = rhythm.due(tn)
                        if slot is not None:
                            ev = self._rescan(ring, slot, rate, a, bg, floor, lo, hi, hann)
                            if ev and not any(abs(ev["a0"] - r_) < 0.6 for r_ in recent):
                                self._found(ev, tn, last_beep_t, rate, "rhythm")
                                last_beep_t = ev["a0"]
                                recent.append(ev["a0"])
                                rhythm.accepted(ev["a0"])
                            else:
                                rhythm.missed()
                    was_on = on
                    self.audio_rms, self.audio_tone = rms, tone
            except FileNotFoundError:
                self.set_notice("mic", "warning", "Microphone software missing",
                                "Install it with: sudo apt install -y alsa-utils")
                self.audio_restart.wait(60)
            except Exception:
                log.exception("audio error")
                time.sleep(10)
            finally:
                if proc:
                    proc.kill()
                    proc.wait()
            time.sleep(2)

    @staticmethod
    def _fine_freq(x, rate, centre):
        """Pitch of the loudest 50 ms of a beep, from a zero-padded spectrum (about 5 Hz steps)."""
        if np:
            sp = np.abs(np.fft.rfft(x * np.hanning(len(x)), 8 * len(x))) ** 2
            f = np.arange(len(sp)) * rate / (8 * len(x))
            m = (f >= max(centre - 250, 200)) & (f <= centre + 250)
            return int(f[m][int(np.argmax(sp[m]))])
        return centre

    def _log_beep(self, cur, last_t0, rate):
        """Judge one finished beep. With numpy a chirp must be strong, short and sweep upwards (our AED:
        about 2100 -> 2750 Hz in ~0.1 s); random noise rarely does that. Stores it and returns True when accepted."""
        try:
            dur = round(cur["a1"] - cur["a0"], 2)       # on the audio clock (the sound's own time)
            if np:
                rise = cur.get("f1", 0) - cur.get("f0", 0)
                if cur["ratio"] < cur["snr"] or dur > cur["max_len"] or (cur["sweep"] and rise < cur["sweep"]):
                    return False
                pk = cur.get("pk") or []
                if cur["sweep"]:                 # a click is one sharp burst; a chirp is a pitch that rises steadily
                    if len(pk) < 3 or not (np.corrcoef(np.arange(len(pk)), pk)[0, 1] >= 0.5):
                        return False
            self._store_beep(cur, last_t0, rate)
            return True
        except Exception:
            log.exception("beep log")
            return False

    def _store_beep(self, cur, last_t0, rate, kind=""):
        """Write one accepted beep to the database and the log: when, how long, pitch, loudness, gap."""
        dur = round(cur["a1"] - cur["a0"], 2)
        freq = self._fine_freq(cur["x"], rate, cur["freq"]) if cur.get("x") is not None else cur["freq"]
        gap = round(cur["a0"] - last_t0, 2) if last_t0 is not None else None
        self.store.beep(cur["wall"], dur, freq, round(cur["rms"]), cur["ratio"], gap, kind)
        log.info("beep%s: %.2f s, %d Hz (sweep %d -> %d Hz), loudness %d, strength %.1f, gap %s s",
                 " (%s)" % kind if kind else "", dur, freq, cur.get("f0", freq), cur.get("f1", freq), cur["rms"],
                 cur["ratio"], gap)

    def _found(self, ev, tn, last_t0, rate, kind):
        """Store a beep found by looking again at a moment where the beat said one was due."""
        try:
            ago = tn - ev["a0"]
            ev["wall"], ev["t0"] = time.time() - ago, mono() - ago
            self._store_beep(ev, last_t0, rate, kind)
            self.beeps.append(ev["t0"])
        except Exception:
            log.exception("beep found")

    @staticmethod
    def _rescan(ring, t_c, rate, a, bg, floor, lo, hi, hann):
        """Look again, with relaxed limits, at the stored sound around a moment (t_c +- 0.7 s) where a beep was due.
        Returns a beep (like a normal one) or None. The relaxed limits are safe because the time is known."""
        try:
            if ring is None or bg is None or not floor:
                return None
            n, step = len(hann), 100
            s0, s1 = int((t_c - 0.7) * rate), int((t_c + 0.7) * rate) + n
            seg = ring.get(s0, s1)
            if seg is None:
                return None
            idx = np.arange(0, len(seg) - n + 1, step)
            fr = np.stack([seg[i:i + n] for i in idx])
            fr -= fr.mean(axis=1, keepdims=True)
            rms = np.sqrt((fr * fr).mean(axis=1))
            band = (np.abs(np.fft.rfft(fr * hann, axis=1)) ** 2)[:, int(lo * n / rate):int(hi * n / rate) + 1]
            if band.shape[1] != len(bg):
                return None
            kk = band.argmax(axis=1)
            ratio, pk = np.zeros(len(fr)), np.zeros(len(fr))
            for i in range(len(fr)):
                k = int(kk[i])
                a0_, a1_ = max(k - 2, 0), k + 3
                ratio[i] = band[i, a0_:a1_].sum() / (bg[a0_:a1_].sum() + 1e-9)
                pk[i] = (int(lo * n / rate) + k) * rate / n
            snr, lx = a.get("snr", 6), a.get("loud_x", 3)
            cand = (ratio >= 0.4 * snr) & (rms >= 0.7 * lx * floor)
            if not cand.any():
                return None
            b = int(np.argmax(np.where(cand, ratio, -1.0)))
            if ratio[b] < 0.8 * snr:
                return None
            # the beep = the frames around the best one that are at least a quarter as strong (noise has no such core)
            ok = cand & (ratio >= 0.25 * ratio[b])
            lft = rgt = b
            while lft - 1 >= 0 and (ok[lft - 1] or (lft - 2 >= 0 and ok[lft - 2])):
                lft -= 1
            while rgt + 1 < len(ok) and (ok[rgt + 1] or (rgt + 2 < len(ok) and ok[rgt + 2])):
                rgt += 1
            while not ok[lft]:
                lft += 1
            while not ok[rgt]:
                rgt -= 1
            dur = ((rgt - lft) * step + n) / rate
            rise = pk[rgt] - pk[lft]
            sweep = a.get("sweep", 400)
            if dur > a.get("max_len", 0.6) * 1.25 or rgt - lft < 3 or (sweep and rise < min(sweep, 150)):
                return None
            run = np.arange(lft, rgt + 1)
            if sweep and np.corrcoef(run, pk[lft:rgt + 1])[0, 1] < 0.6:     # the pitch must rise steadily
                return None
            return {"a0": (s0 + lft * step) / rate, "a1": (s0 + rgt * step + n) / rate, "f0": int(pk[lft]),
                    "f1": int(pk[rgt]), "ratio": float(ratio[b]), "rms": float(rms[b]),
                    "x": fr[b].copy(), "freq": int(pk[b])}
        except Exception:
            log.exception("beep rescan")
            return None

    def beeps_in(self, now, secs=120):
        return sum(1 for b in list(self.beeps) if now - b <= secs)

    # ---- decision ----
    @staticmethod
    def period_of(times):
        """Typical time between indications. A Defibtech 'double blink' is two quick flashes (under 1.5 s apart)
        that count as ONE indication, so pairs are merged before the period is measured."""
        times = sorted(times)
        starts = [t for i, t in enumerate(times) if i == 0 or t - times[i - 1] >= 1.5]
        if len(starts) < len(times) and len(starts) >= 2:
            times = starts
        diffs = [b - a for a, b in zip(times, times[1:]) if b - a > 0.3]
        return round(statistics.median(diffs), 1) if diffs else None

    def chirp_windows(self, gap=300):
        """Chirp windows seen: [(start, last_beep, beeps_caught)] oldest first. The AED chirps 6 times, 10 s apart,
        in a 60 s window about every 30 minutes while it needs attention. Beeps more than `gap` s apart = new window."""
        out = []
        for b in sorted(self.beeps):
            if out and b - out[-1][1] <= gap:
                out[-1][1] = b
                out[-1][2] += 1
            else:
                out.append([b, b, 1])
        return [tuple(w) for w in out]

    def _chirp_check(self, now, status):
        """While the light says 'attention', a chirp window should come about every 31 minutes. Missing for 40 min
        means the beep detection (or the microphone) probably has a problem. Not alerted: only a notice."""
        w = self.chirp_windows()
        if (self.cfg["audio"]["enabled"] and status == "ATTENTION" and w and now - self.started > 2400
                and now - w[-1][1] > 2400):
            self.set_notice("nochirp", "warning", "No chirp heard for %s" % fmt_dur(now - w[-1][1]),
                            "The light shows attention, so the AED should chirp about every 31 minutes. "
                            "Check the microphone (Settings, Sound).", alert=False)
        else:
            self.clear_notice("nochirp")

    def forecast(self, now):
        """What to expect next. Estimates from what was measured: the flash rhythm, the chirp rhythm and the
        daily 'still running' message. 'eta' is seconds from now (negative = late)."""
        out = {"flash": None, "beep": None, "heartbeat": None}
        last = self.flashes[-1] if self.flashes else None
        fl = self.flash_summary(now, 60)
        p = self.period_of(fl["G"] or fl["R"] or fl["U"])
        if last and p:
            late = now - last[0]
            eta = p - (late % p) if late < 3 * p + 2 else p - late
            out["flash"] = {"period": p, "eta": round(eta, 1), "colour": last[1],
                            "overdue": late > 3 * p + 2, "late": round(late)}
        if self.cfg["audio"]["enabled"]:
            if self.status in ("ATTENTION", "SERVICE", "DARK", "IRREGULAR"):
                w = self.chirp_windows()
                if w:
                    cur = w[-1]
                    inw = sorted(b for b in self.beeps if b >= cur[0])
                    steps = [b - a for a, b in zip(inw, inw[1:]) if 5 <= b - a <= 15]
                    step = statistics.median(steps) if steps else 10.0
                    ago = now - cur[1]
                    starts = [b[0] for b in w]
                    gaps = [b - a for a, b in zip(starts, starts[1:]) if 600 <= b - a <= 7200]
                    interval = statistics.median(gaps) if gaps else 1860.0
                    if cur[2] < 6 and ago <= step * 2.5:
                        out["beep"] = {"kind": "chirp", "eta": round(step - ago, 1), "step": round(step, 1),
                                       "count": cur[2], "of": 6, "basis": "measured" if steps else "typical"}
                    else:
                        eta = cur[0] + interval - now
                        out["beep"] = {"kind": "burst", "eta": round(eta), "interval": round(interval),
                                       "count": cur[2], "of": 6, "last_ago": round(ago),
                                       "basis": "measured" if gaps else "typical",
                                       "overdue": eta < -0.25 * interval}
                else:
                    out["beep"] = {"kind": "none_yet"}
            else:
                out["beep"] = {"kind": "quiet"}                 # healthy AED: no chirps expected
        hb = self.cfg["alerts"].get("heartbeat_hour", -1)
        if hb is not None and hb >= 0:
            lt = time.localtime()
            left = ((hb - lt.tm_hour) * 3600 - lt.tm_min * 60 - lt.tm_sec) % 86400
            if lt.tm_hour == hb and self.alerter.last_heartbeat_day == lt.tm_yday:
                left = 86400 - (lt.tm_min * 60 + lt.tm_sec)      # today's message is already sent
            out["heartbeat"] = {"eta": left, "hour": hb}
        return out

    def flash_summary(self, now, secs):
        recent = [e for e in self.flashes if now - e[0] <= secs]
        out = {"R": [], "G": [], "U": []}
        for e in recent:
            out[e[1]].append(e[0])
        return out

    def _evaluate(self, now):
        d = self.cfg["detection"]
        ft = d["flash_timeout"]
        if self.find_until and self.find_manual:
            return "FINDING", "Searching for the flashing light, %d s left." % max(self.find_until - now, 0)
        if now - self.frame_t > 15:
            if not self.frame_t:
                if now - self.started < 45:
                    return "STARTING", "Waiting for the camera..."
                return "CAMERA_ERROR", "Camera has not delivered any picture yet."
            return "CAMERA_ERROR", "No new picture from the camera for %s." % fmt_dur(now - self.frame_t)
        if is_zoll(self.cfg):
            return self._evaluate_zoll(now)
        if not d["roi"]:
            return "NO_ROI", self.find_result or STATUS["NO_ROI"][2]
        fl = self.flash_summary(now, ft)
        steady = self.run_colour if self.run_start and now - self.run_start >= d["steady_seconds"] else None
        if steady == "R":
            return "SERVICE", "Red light on for %s." % fmt_dur(now - self.run_start)
        if len(fl["R"]) >= 2 or (fl["R"] and len(fl["R"]) >= len(fl["G"]) and now - self.analysis_start > ft):
            p = self.period_of(fl["R"])
            return "ATTENTION", ("Red flash every %.1f s." % p if p else "Red flash seen.") + \
                (" %d beeps heard." % self.beeps_in(now) if self.cfg["audio"]["enabled"] and self.beeps_in(now) else "")
        if self.cfg["audio"]["enabled"] and self.beeps_in(now) >= self.cfg["audio"]["beeps_for_alert"]:
            return "BEEPING", "%d beeps in the last 2 minutes." % self.beeps_in(now)
        if steady == "G":
            return "IN_USE", "Green light on for %s." % fmt_dur(now - self.run_start)
        win = [s for s in self.samples if now - s[0] <= 5]
        if win and sum(1 for s in win if s[1] == "W") > 0.8 * len(win):
            return "OVEREXPOSED", "The status window is washed out. Lower exposure (EV) or the box."
        if fl["G"]:
            longer = self.flash_summary(now, 60)["G"]
            p = self.period_of(longer)
            if p and len(longer) >= 4 and not (d["period_min"] <= p <= d["period_max"]):
                return "IRREGULAR", "Green flash every %.1f s (normal is %g-%g s)." % (p, d["period_min"], d["period_max"])
            return "READY", ("Green flash every %.1f s." % p) if p else "Green flash seen."
        if len(fl["U"]) > 15:
            return "UNCLEAR", ("%d flashes in %d s: far too many for an AED. The picture is noisy or the room "
                               "light is changing. Lower the exposure (EV), make the box smaller or raise "
                               "'Flash brightness jump'." % (len(fl["U"]), ft))
        if len(fl["U"]) >= 2:
            return "UNCLEAR", "%d flashes in %d s but the colour is unclear." % (len(fl["U"]), ft)
        if now - self.analysis_start < ft:
            return "STARTING", "Watching for the status flash (up to %d s)..." % ft
        last = self.flashes[-1][0] if self.flashes else None
        why = ("No flash for %s." % fmt_dur(now - last)) if last else "No flash seen since monitoring started."
        if self.view_std is not None and self.view_std < 5:
            why += " The camera picture is almost uniform: lens covered, camera knocked or room dark."
        elif self.view_bad_since:
            why += " The camera view has changed: AED or camera may have been moved."
        return "DARK", why

    def _tick_loop(self):
        sd_notify("READY=1")
        while True:
            time.sleep(1)
            try:
                self._tick(mono())
            except Exception:
                log.exception("tick error")
            if mono() - self.analyze_alive < 30:      # only feed the watchdog if healthy
                sd_notify("WATCHDOG=1")

    def _tick(self, now):
        change = None
        with self.lock:
            cand, detail = self._evaluate(now)
            if cand != self.cand:
                self.cand, self.cand_since = cand, now
            if self.status in QUICK_STATUS or cand in QUICK_STATUS:
                need = 2
            elif cand == "IN_USE":
                need = 5          # someone may be using the AED: tell people quickly
            else:
                need = self.cfg["detection"]["confirm_seconds"]
            if cand == self.status:
                self.detail = detail
            elif now - self.cand_since >= need:
                change = (self.status, cand, detail)
                self.status, self.detail = cand, detail
                self.status_since, self.status_since_wall = now, time.time()
            status, detail_now, since = self.status, self.detail, self.status_since
            view_bad = self.view_bad_since
        if change:
            self._on_change(*change)
        self.alerter.tick(now, status, detail_now)

        # camera stuck (no or identical pictures): kill rpicam-vid, the camera loop starts a new one
        last = self.frame_t or self.started
        if not self.demo and now - last > 20:
            if now - self.cam_kicked > 60:
                self.cam_kicked = now
                self.cam_kicks += 1
                proc = self.children.get("camera")
                log.warning("no new picture for %.0f s: restarting the camera", now - last)
                if proc and proc.poll() is None:
                    proc.kill()
                else:
                    self.cam_restart.set()
            if self.cam_kicks >= 3:
                self.set_notice("camstuck", "critical", "Camera stuck",
                                "The camera gives no pictures even after restarting it. Restart the "
                                "Pi (sudo reboot). If that does not help, check the camera cable.")
        elif self.cam_kicks and now - last < 5:
            self.cam_kicks = 0
            self.clear_notice("camstuck")

        if view_bad and now - view_bad > 60:
            self.set_notice("view", "warning", "Camera view changed",
                            "The picture looks different from when the box was set. "
                            "The camera or AED may have been moved or blocked.")
            if status == "READY" and now - since > 600:
                self.rebase_view()
        elif not view_bad and "view" in self.notices and status == "READY":
            self.clear_notice("view")

        d = self.cfg["detection"]
        if (d["auto_refind"] and status == "DARK" and not self.find_until
                and now - since >= d["refind_after"] and now - self.last_refind >= 600):
            self.last_refind = now
            self.start_find(manual=False)
        if status == "READY" and "moved" in self.notices and now - since > 300:
            self.clear_notice("moved")

        m = int(time.time() // 60)
        if m != self.minute_mark:
            self.minute_mark = m
            self._record_minute(now, status)
        if self.updater.pending() and now - self.started > 90 and now - self.frame_t < 15:
            self.updater.confirm()
            self.store.event("info", "UPDATE", "New version %s is running fine" % VERSION)
        if now - self.last_health >= 60:
            self.last_health = now
            self._health_check()
        if is_zoll(self.cfg):
            self._zoll_reload()
        self._door_check(now)
        if now - getattr(self, "last_chirp", -1e9) >= 60:
            self.last_chirp = now
            self._chirp_check(now, status)
        if now - getattr(self, "last_expiry", -1e9) >= 3600:
            self.last_expiry = now
            self._expiry_check()
        ping = self.cfg["alerts"]["ping_url"]
        if ping and now - self.last_ping >= 300 and status != "CAMERA_ERROR":
            self.last_ping = now
            threading.Thread(target=self._ping, args=(ping,), daemon=True).start()
        day = time.localtime().tm_yday
        if day != self.purge_day:
            self.purge_day = day
            self.store.purge(self.cfg["storage"]["retention_days"])
            self._prune_snapshots(self.cfg["storage"]["max_snapshots"])

    def _expiry_check(self):
        """Pads and battery: a notice on the dashboard while 90 days or less are left (the text updates daily) and
        ONE alert each time a step (90, 60, 30, 14, 7, 0 days) is passed. The last step is remembered in a file."""
        try:
            info = expiry_info(self.cfg["site"])
            path = os.path.join(self.data_dir, "expiry_state.json")
            try:
                with open(path) as f:
                    done = json.load(f)
            except (OSError, ValueError):
                done = {}
            changed = False
            for item, label, verb in (("pads", "Pads", "expire"), ("battery", "Battery", "expires")):
                e, key = info[item], item + "_expiry"
                if e["days"] is None or e["days"] > 90:
                    self.clear_notice(key)
                    changed |= done.pop(item, None) is not None
                    continue
                d = e["days"]
                title = ("%s expired %d day(s) ago" % (label, -d) if d < 0 else
                         "%s %s today" % (label, verb) if d == 0 else "%s %s in %d days" % (label, verb, d))
                detail = "Expiry date %s. Order and fit new %s before then." % (e["date"], label.lower())
                self.set_notice(key, e["level"], title, detail, alert=False)
                step = min(x for x in EXPIRY_STEPS if d <= x)
                if done.get(item) != step:
                    done[item] = step
                    changed = True
                    self.alerter.notice(key + str(step), e["level"], title, detail, cooldown=0)
            if changed:
                tmp = path + ".tmp"
                with open(tmp, "w") as f:
                    json.dump(done, f)
                os.replace(tmp, path)
        except Exception:
            log.exception("expiry check")

    def _ping(self, url):
        try:
            http_request(url, timeout=15)
        except Exception as e:
            log.warning("ping failed: %s", self.alerter._clean(str(e)))

    def _on_change(self, old, new, detail):
        level, title = status_info(self.cfg, new)[:2]
        snap = self.save_snapshot(new, prefer_flash=True) if level != "info" else ""
        log.info("status %s -> %s: %s", old, new, detail)
        self.store.event(level, new, "%s. %s" % (title, detail),
                         os.path.basename(snap) if snap else "")
        self.alerter.on_change(old, new, detail, snap)

    def _record_minute(self, now, status):
        with self.lock:
            fl = self.flash_summary(now, 60)
            period = self.period_of(fl["G"] or fl["R"])
            bright = self.light["bright"] if self.light else None
        self.store.minute((time.time() // 60) * 60, status, len(fl["G"]), len(fl["R"]),
                          bright, period, self.beeps_in(now, 60))
        try:
            sn = self.probe.snapshot(self.children, "min")
            self.store.sysminute((time.time() // 60) * 60, sn["load"][0], sn["cpu"],
                                 sn["mem"]["used_pct"] if sn["mem"] else None, sn["temp"], sn["wifi_dbm"],
                                 self.fps, self.system.get("dropped", 0), sn["mon"]["cpu"] if sn["mon"] else None)
        except Exception:
            log.exception("system history")

    # ---- Pi health: power, heat, disk, memory, speed ----
    def _health_check(self):
        s = {}
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                s["temp"] = round(int(f.read()) / 1000, 1)
        except (OSError, ValueError):
            pass
        try:
            out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True,
                                 text=True, timeout=5).stdout
            s["throttled"] = int(out.strip().split("=")[1], 16)
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            pass
        try:
            s["disk_free_mb"] = shutil.disk_usage(self.data_dir).free // (1024 * 1024)
        except OSError:
            pass
        try:
            with open("/proc/meminfo") as f:
                mem = dict(l.split(":", 1) for l in f)
            s["mem_free_mb"] = int(mem["MemAvailable"].split()[0]) // 1024
        except (OSError, KeyError, ValueError):
            pass
        s["dropped"] = self.dropped
        self.dropped = 0
        self.system = s
        th = s.get("throttled", 0)
        if th & 0x1:
            self.set_notice("power", "warning", "Power supply too weak",
                            "The Pi reports under-voltage now. Use a good 5 V 2.5 A supply and cable.")
        elif th & 0x10000:
            self.set_notice("power", "warning", "Power dropped earlier",
                            "The Pi had under-voltage since boot. Check the power supply.", alert=False)
        else:
            self.clear_notice("power")
        if s.get("temp", 0) >= 75:
            self.set_notice("heat", "warning", "Pi is overheating",
                            "CPU at %.0f C. Improve ventilation of the enclosure." % s["temp"])
        elif s.get("temp", 0) < 70:
            self.clear_notice("heat")
        free = s.get("disk_free_mb")
        if free is not None and free < 200:
            self._prune_snapshots(max(10, self.cfg["storage"]["max_snapshots"] // 4))
            self.set_notice("disk", "warning", "Storage almost full",
                            "Only %d MB free on the SD card. Old photos were deleted." % free)
        elif free is not None and free > 400:
            self.clear_notice("disk")
        # more than 10% of frames skipped = short flashes can be missed
        fps = self.target_fps()
        if s["dropped"] > 0.1 * fps * 60:
            self.set_notice("slow", "warning", "Pi too slow for this frame rate",
                            "%d frames skipped in the last minute. Lower 'Frames per second' "
                            "or make the box smaller." % s["dropped"])
        elif s["dropped"] == 0:
            self.clear_notice("slow")

    # ---- snapshots ----
    def current_jpeg(self, prefer_flash=False):
        f = self.flash_frame if prefer_flash and self.flash_frame is not None and \
            mono() - self.flash_frame.t < 10 else self.latest
        if f is None:
            return None
        try:
            return frame_to_jpeg(f, 90)
        except Exception:
            log.exception("snapshot encode")
            return None

    def save_snapshot(self, tag, prefer_flash=False):
        j = self.current_jpeg(prefer_flash)
        if not j:
            return ""
        path = os.path.join(self.snap_dir, "%s_%s.jpg" % (time.strftime("%Y%m%d-%H%M%S"),
                                                          re.sub("[^A-Za-z_]", "", tag)))
        try:
            with open(path, "wb") as f:
                f.write(j)
        except OSError as e:
            log.error("could not save snapshot: %s", e)
            return ""
        return path

    def snapshots(self, limit=60):
        try:
            names = sorted((n for n in os.listdir(self.snap_dir) if n.endswith(".jpg")), reverse=True)
        except OSError:
            return []
        return names[:limit]

    def _prune_snapshots(self, keep):
        for n in self.snapshots(1000000)[keep:]:
            try:
                os.remove(os.path.join(self.snap_dir, n))
            except OSError:
                pass

    # ---- state for the dashboard ----
    def state(self):
        now = mono()
        with self.lock:
            live = ["N"] * 120
            rank = "NDWgrUGR"
            for t, k in self.samples:
                age = now - t
                if age < 60:
                    i = 119 - int(age * 2)
                    if rank.index(k) > rank.index(live[i]):
                        live[i] = k
            level, title, helptext = status_info(self.cfg, self.status)
            fl = self.flash_summary(now, 60)
            last = self.flashes[-1] if self.flashes else None
            st = {
                "now": time.time(), "version": VERSION, "demo": self.demo,
                "site": self.cfg["site"], "status": self.status, "level": level,
                "title": title, "help": helptext, "detail": self.detail,
                "since": self.status_since_wall, "for": round(now - self.status_since),
                "pending": None if self.cand == self.status else {
                    "status": self.cand, "title": status_info(self.cfg, self.cand)[1],
                    "for": round(now - self.cand_since)},
                "period": self.period_of(fl["G"] or fl["R"] or fl["U"]),
                "flashes_min": {"G": len(fl["G"]), "R": len(fl["R"]), "U": len(fl["U"])},
                "last_flash": {"colour": last[1], "ago": round(now - last[0], 1),
                               "ms": round(last[2] * 1000)} if last else None,
                "light": self.light,
                "forecast": self.forecast(now),
                "roi": self.cfg["detection"]["roi"],
                "zoomed": self.cfg["camera"]["crop"] != [0.0, 0.0, 1.0, 1.0],
                "finding": round(max(self.find_until - now, 0)) if self.find_until else 0,
                "finding_manual": self.find_manual,
                "find_result": self.find_result,
                "fps": self.fps, "frame_age": round(now - self.frame_t, 1) if self.frame_t else None,
                "uptime": now - self.started,
                "view": {"corr": None if self.view_corr is None else round(self.view_corr, 2),
                         "std": None if self.view_std is None else round(self.view_std, 1)},
                "audio": {"enabled": self.cfg["audio"]["enabled"],
                          "rms": round(self.audio_rms), "tone": self.audio_tone,
                          "beeps": self.beeps_in(now),
                          "window": (lambda w: {"count": w[-1][2], "of": 6, "ago": round(now - w[-1][1]),
                                                "windows": len(w)} if w else None)(self.chirp_windows())},
                "alerts": {"channels": self.alerter.channels(), "active": self.alerter.active,
                           "results": list(self.alerter.results)[:20]},
                "notices": [dict(v, key=k) for k, v in self.notices.items()],
                "system": self.system,
                "target_fps": self.target_fps(),
                "live": "".join(live),
                "profile": self.cfg["aed"]["profile"],
                "zoll": None if not is_zoll(self.cfg) else {
                    "taught": bool(self.zoll["model"]), "problem": self.zoll["problem"], "box": self.zoll["box"],
                    "read": self.zoll["read"], "label": self.zoll["label"],
                    "held": round(now - self.zoll["since"]) if self.zoll["label"] else None,
                    "learned_from": (self.zoll["model"] or {}).get("counts")},
            }
        if not st["alerts"]["channels"]:
            st["notices"].append({"key": "noalert", "level": "warning", "title": "No alerts set up",
                                  "detail": "Nobody will be told about problems. Add Telegram, "
                                            "WhatsApp or email in Settings.", "since": None})
        if now - self.ready_cache_t > 60:             # a database query: once a minute is plenty
            wall = time.time()
            self.ready_cache = (self.store.ready_share(wall - 86400), self.store.ready_share(wall - 7 * 86400))
            self.ready_cache_t = now
        st["ready_24h"], st["ready_7d"] = self.ready_cache
        st["expiry"] = expiry_info(self.cfg["site"])
        dr, dc = self.door, self.cfg.get("door", {})
        st["door"] = {"enabled": bool(dc.get("enabled")), "state": dr["state"], "since": dr["since_wall"] or None,
                      "open_for": round(now - dr["since"]) if dr["state"] == "open" else None,
                      "last_open": dr["last_open"], "last_close": dr["last_close"],
                      "limit_min": dc.get("open_alert_minutes", 5)}
        cl, cm = self.climate, self.cfg.get("climate", {})
        st["climate"] = {"enabled": bool(cm.get("enabled")), "t": cl["t"], "h": cl["h"], "dew": cl["dew"],
                         "age": round(time.time() - cl["ts"]) if cl["ts"] else None, "error": cl["error"],
                         "min24": cl["min24"], "max24": cl["max24"],
                         "limits": {k: cm.get(k) for k in ("temp_low_warn", "temp_low_crit", "temp_high_warn",
                                                           "temp_high_crit", "hum_high_warn", "hum_high_crit")}}
        cc = self.cfg.get("call", {})
        st["call"] = {"enabled": bool(cc.get("enabled")), "contacts": len(cc.get("list", [])),
                      "ring_seconds": cc.get("ring_seconds", 30), "gpio": cc.get("gpio", 27),
                      "hold_seconds": cc.get("hold_seconds", 3), "state": self.callstate["state"],
                      "since": self.callstate["since"] or None, "pressed": self.callstate["pressed"],
                      "last": self.callstate["last"], "last_ts": self.callstate["last_ts"]}
        st["sys"] = self.probe.quick(self.children)
        st["dashboard"] = self.web_ctl.info() if self.web_ctl else None
        c, hist = self.cfg["camera"], list(self.fps_hist)
        st["camera"] = {"fps": self.fps, "target_fps": self.target_fps(), "width": self.cam_size[0],
                        "height": self.cam_size[1], "format": c["format"], "analysed": self.frame_count,
                        "dropped": self.dropped, "starts": self.cam_starts, "started": self.cam_started_wall or None,
                        "fps_min": min(hist) if hist else None,
                        "fps_avg": round(sum(hist) / len(hist), 1) if hist else None,
                        "shutter": c["shutter"], "ev": c["ev"], "flip": bool(c["flip"])}
        st["net"] = self.probe.cached("net", 60, net_info) or {}
        return st

    def diagnostics_text(self):
        """One text file with everything needed to find out why something is wrong."""
        st = self.state()
        det = self.probe.details(self.children, st)
        lines = ["AED Monitor diagnostics", "=" * 60,
                 "Created: " + time.strftime("%Y-%m-%d %H:%M:%S"), "Version: " + VERSION,
                 "Site: %(name)s %(location)s" % self.cfg["site"],
                 "Status: %s - %s (%s)" % (st["title"], st["detail"], st["level"]),
                 "Monitor running for: %s" % fmt_dur(st["uptime"]), "", "HEALTH CHECKS"]
        lines += ["  [%s] %s: %s" % (c["level"].upper(), c["name"], c["text"]) for c in det.get("checks", [])]
        for k in ("now", "disk", "throttled", "wifi", "addresses", "tailscale", "services", "ntp_synced", "software"):
            lines += ["", k.upper(), json.dumps(det.get(k), indent=1, default=str)]
        lines += ["", "NOTICES"] + ["  %s: %s" % (n["title"], n["detail"]) for n in st["notices"]]
        lines += ["", "RECENT ALERT RESULTS"] + [
            "  %s %s %s %s %s" % (time.strftime("%m-%d %H:%M:%S", time.localtime(r["ts"])), r["channel"],
                                   "ok" if r["ok"] else "FAILED", r["kind"], r["error"]) for r in st["alerts"]["results"]]
        lines += ["", "SETTINGS (secrets hidden)", json.dumps(masked(self.cfg), indent=1)]
        lines += ["", "LAST 60 EVENTS"] + ["  %s [%s] %s" % (time.strftime("%m-%d %H:%M:%S", time.localtime(e["ts"])),
                                                           e["level"], e["message"]) for e in self.store.events(60)]
        try:
            with open(os.path.join(self.data_dir, "aedmon.log"), errors="replace") as f:
                lines += ["", "LAST 120 LOG LINES"] + [l.rstrip() for l in f.readlines()[-120:]]
        except OSError:
            pass
        return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Software update from GitHub - only when someone asks for it
# --------------------------------------------------------------------------
class Updater:
    """git-based update of the folder this file lives in, with automatic rollback."""
    BRANCH = "main"

    def __init__(self, data_dir):
        self.dir = HERE
        self.prev_file = os.path.join(data_dir, "update_prev")
        self.pending_file = os.path.join(data_dir, "update_pending")
        self.lock = threading.RLock()
        self.last_check = None

    def available(self):
        if not shutil.which("git"):
            return False, "git is not installed (sudo apt install -y git)"
        if not os.path.isdir(os.path.join(self.dir, ".git")):
            return False, "this folder is not a copy of the GitHub repository"
        return True, ""

    def git(self, *args, timeout=60):
        r = subprocess.run(["git", "-C", self.dir] + list(args), capture_output=True,
                           text=True, timeout=timeout)
        if r.returncode != 0:
            msg = (r.stderr or r.stdout).strip().splitlines()
            raise RuntimeError(msg[-1] if msg else "git %s failed" % args[0])
        return r.stdout.rstrip()          # keep leading spaces: "git status" columns

    def info(self):
        ok, why = self.available()
        if not ok:
            return {"available": False, "reason": why, "version": VERSION}
        try:
            return {"available": True, "version": VERSION, "commit": self.git("rev-parse", "--short", "HEAD"),
                    "date": self.git("log", "-1", "--format=%cd", "--date=format:%d %b %Y %H:%M"),
                    "subject": self.git("log", "-1", "--format=%s"),
                    "undo": os.path.exists(self.prev_file), "last_check": self.last_check}
        except Exception as e:
            return {"available": False, "reason": str(e), "version": VERSION}

    def check(self):
        with self.lock:
            ok, why = self.available()
            if not ok:
                raise RuntimeError(why)
            self.git("fetch", "--quiet", "origin", self.BRANCH, timeout=180)
            ref = "origin/" + self.BRANCH
            behind = int(self.git("rev-list", "--count", "HEAD.." + ref) or 0)
            changes = self.git("log", "--format=%h  %s  (%cr)", "HEAD.." + ref).splitlines()[:30] if behind else []
            local = self.git("status", "--porcelain", "--untracked-files=no").splitlines()
            self.last_check = {"ts": time.time(), "behind": behind, "changes": changes,
                               "local_changes": local}
            return self.last_check

    def _verify(self):
        r = subprocess.run([sys.executable, "-m", "py_compile", os.path.join(self.dir, "aedmon.py")],
                           capture_output=True, text=True, timeout=180)
        if r.returncode:
            err = (r.stderr or "").strip().splitlines()
            raise RuntimeError("the new version has an error: " + (err[-1] if err else "compile failed"))

    def _switch(self, target):
        prev = self.git("rev-parse", "HEAD")
        self.git("reset", "--hard", target)
        try:
            self._verify()
        except Exception:
            self.git("reset", "--hard", prev)
            raise
        return prev

    def apply(self, force=False):
        with self.lock:
            st = self.check()
            if not st["behind"]:
                return None
            if st["local_changes"] and not force:
                raise RuntimeError("files were edited on the Pi (%s). They would be overwritten. "
                                   "Run on the Pi: python3 aedmon.py --update --force"
                                   % ", ".join(l[3:] for l in st["local_changes"]))
            prev = self._switch("origin/" + self.BRANCH)
            with open(self.prev_file, "w") as f:
                f.write(prev)
            with open(self.pending_file, "w") as f:
                json.dump({"prev": prev, "tries": 0}, f)
            return self.git("log", "-1", "--format=%h  %s")

    def undo(self):
        with self.lock:
            if not os.path.exists(self.prev_file):
                raise RuntimeError("there is no earlier version to go back to")
            with open(self.prev_file) as f:
                prev = f.read().strip()
            self._switch(prev)
            os.remove(self.prev_file)
            if os.path.exists(self.pending_file):
                os.remove(self.pending_file)
            return self.git("log", "-1", "--format=%h  %s")

    def pending(self):
        return os.path.exists(self.pending_file)

    def confirm(self):
        try:
            os.remove(self.pending_file)
        except OSError:
            pass

    def guard_startup(self):
        """Called at start. If a fresh update failed to come up twice, go back."""
        if not self.pending():
            return False
        try:
            with open(self.pending_file) as f:
                d = json.load(f)
        except (OSError, ValueError):
            self.confirm()
            return False
        d["tries"] = d.get("tries", 0) + 1
        if d["tries"] > 2:
            self.rollback_to(d["prev"])
            return True
        with open(self.pending_file, "w") as f:
            json.dump(d, f)
        return False

    def rollback_to(self, prev):
        log.error("new version did not start properly, going back to %s", prev[:7])
        self.git("reset", "--hard", prev)
        self.confirm()
        try:
            os.remove(self.prev_file)
        except OSError:
            pass


# --------------------------------------------------------------------------
# Web server
# --------------------------------------------------------------------------
class AuthGuard:
    """Slows down password guessing: 10 failures from one address = 5 min lock."""

    def __init__(self):
        self.lock = threading.Lock()
        self.fails = {}

    def blocked(self, ip):
        with self.lock:
            n, until = self.fails.get(ip, (0, 0))
            return until > mono()

    def failed(self, ip):
        with self.lock:
            n, until = self.fails.get(ip, (0, 0))
            n += 1
            self.fails[ip] = (0, mono() + 300) if n >= 10 else (n, until)
            if n >= 10:
                log.warning("too many wrong passwords from %s, blocked for 5 min", ip)

    def ok(self, ip):
        with self.lock:
            self.fails.pop(ip, None)


# --------------------------------------------------------------------------
# Report: one printable page (Save as PDF from the browser) and a CSV with the same numbers
# --------------------------------------------------------------------------
def report_data(mon, days):
    days = int(min(max(days, 1), 90))
    t = mon.store.trends(days * 24)
    since = time.time() - days * 86400
    return {"days": days, "generated": time.time(), "version": VERSION, "site": mon.cfg["site"],
            "summary": t["summary"], "daily": t["daily"], "expiry": expiry_info(mon.cfg["site"]),
            "events": mon.store.notable(since), "channels": mon.alerter.channels(),
            "uptime": mono() - mon.started, "host": socket.gethostname()}


def report_csv(d):
    rows = [["section", "item", "value"],
            ["report", "generated", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d["generated"]))],
            ["report", "period_days", d["days"]], ["report", "software_version", d["version"]],
            ["site", "name", d["site"].get("name", "")], ["site", "location", d["site"].get("location", "")],
            ["site", "device", d["host"]]]
    labels = {"ready_pct": "ready_percent", "problem_min": "problem_minutes", "outages": "problem_periods",
              "longest_outage_min": "longest_problem_minutes", "incidents": "critical_events",
              "coverage_pct": "monitoring_coverage_percent", "monitor_down_min": "monitor_off_minutes",
              "flashes_green": "green_flashes", "flashes_red": "red_flashes", "avg_period": "avg_flash_period_s"}
    for k, name in labels.items():
        rows.append(["summary", name, "" if d["summary"].get(k) is None else d["summary"][k]])
    for item, v in d["expiry"].items():
        rows.append(["expiry", item + "_date", v["date"]])
        rows.append(["expiry", item + "_days_left", "" if v["days"] is None else v["days"]])
    for r in d["daily"]:
        tot = r["total"] or 1
        rows.append(["daily", r["d"], "ready %d%% / problem %d min / monitored %d min" % (
            round(100.0 * r["ready"] / tot), r["critical"], r["total"])])
    for e in d["events"]:
        rows.append(["event", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e["ts"])),
                     "%s: %s" % (e["status"], e["message"])])
    out = []
    for r in rows:
        cells = []
        for v in r:
            v = str(v)
            if v[:1] in ("=", "+", "-", "@", "\t", "\r"):      # spreadsheet formula guard
                v = "'" + v
            cells.append('"' + v.replace('"', '""') + '"')
        out.append(",".join(cells))
    return "\n".join(out)


def report_html(d):
    e = html.escape
    s = d["summary"]
    when = lambda ts: time.strftime("%d %b %Y %H:%M", time.localtime(ts))

    def val(v, unit=""):
        return "-" if v is None else "%s%s" % (v, unit)

    def mins(m):
        return "0" if not m else ("%d min" % m if m < 120 else "%.1f h" % (m / 60.0))
    ex = []
    for item in ("pads", "battery"):
        v = d["expiry"][item]
        ex.append("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            item.capitalize(), e(v["date"] or "not set"),
            "-" if v["days"] is None else ("expired %d days ago" % -v["days"] if v["days"] < 0
                                           else "%d days left" % v["days"])))
    daily = "".join("<tr><td>%s</td><td>%d%%</td><td>%s</td><td>%s</td></tr>" % (
        e(r["d"]), round(100.0 * r["ready"] / (r["total"] or 1)), mins(r["critical"]), mins(r["total"]))
        for r in reversed(d["daily"])) or '<tr><td colspan="4">No history yet.</td></tr>'
    events = "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (
        when(x["ts"]), e(x["level"]), e(x["message"])) for x in d["events"]) or \
        '<tr><td colspan="3">No problems or warnings in this period.</td></tr>'
    site = d["site"]
    return """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>AED Monitor report</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{font:14px/1.45 system-ui,Segoe UI,Arial,sans-serif;color:#111;max-width:860px;margin:24px auto;padding:0 16px}
h1{margin:0 0 4px}h2{margin:26px 0 8px;font-size:15px;text-transform:uppercase;letter-spacing:.06em;color:#444}
.sub{color:#555;margin:0 0 14px}table{border-collapse:collapse;width:100%%}th,td{border:1px solid #ccd;padding:6px 9px;text-align:left}
th{background:#eef1f6}.big{display:flex;gap:10px;flex-wrap:wrap}.big div{flex:1;min-width:140px;border:1px solid #ccd;border-radius:8px;padding:10px}
.big b{display:block;font-size:22px}.big span{color:#555;font-size:12px;text-transform:uppercase}
button{padding:8px 14px;font-size:14px;margin-bottom:12px}@media print{button{display:none}body{margin:0}}</style></head><body>
<button id="print">Print / Save as PDF</button>
<h1>AED Monitor report</h1>
<p class="sub">%(name)s %(loc)s &middot; last %(days)d days &middot; made %(gen)s &middot; device %(host)s &middot; version %(ver)s</p>
<div class="big"><div><span>Ready share</span><b>%(ready)s</b></div><div><span>Problem time</span><b>%(prob)s</b></div>
<div><span>Critical events</span><b>%(inc)s</b></div><div><span>Monitoring coverage</span><b>%(cov)s</b></div></div>
<h2>Summary</h2><table><tbody>
<tr><th>Problem periods</th><td>%(outages)s (longest %(longest)s)</td></tr>
<tr><th>Monitor was switched off</th><td>%(down)s</td></tr>
<tr><th>Flashes seen (green / red)</th><td>%(fg)s / %(fr)s</td></tr>
<tr><th>Average flash period</th><td>%(per)s</td></tr>
<tr><th>Alert channels</th><td>%(ch)s</td></tr>
<tr><th>Monitor running for</th><td>%(up)s</td></tr></tbody></table>
<h2>Pads and battery</h2><table><thead><tr><th>Item</th><th>Expiry date</th><th>Days</th></tr></thead><tbody>%(ex)s</tbody></table>
<h2>Day by day</h2><table><thead><tr><th>Day</th><th>Ready</th><th>Problem time</th><th>Monitored</th></tr></thead><tbody>%(daily)s</tbody></table>
<h2>Problems and warnings</h2><table><thead><tr><th>Time</th><th>Level</th><th>What happened</th></tr></thead><tbody>%(events)s</tbody></table>
<script src="/ui/js/print.js"></script></body></html>""" % {
        "name": e(site.get("name", "") or "AED cabinet"), "loc": e(("(%s)" % site["location"]) if site.get("location") else ""),
        "days": d["days"], "gen": when(d["generated"]), "host": e(d["host"]), "ver": e(d["version"]),
        "ready": val(s["ready_pct"], " %"), "prob": mins(s["problem_min"]), "inc": s["incidents"],
        "cov": val(s["coverage_pct"], " %"), "outages": s["outages"], "longest": mins(s["longest_outage_min"]),
        "down": mins(s["monitor_down_min"]), "fg": s["flashes_green"], "fr": s["flashes_red"],
        "per": val(s["avg_period"], " s"), "ch": e(", ".join(d["channels"]) or "none set up"),
        "up": mins(int(d["uptime"] / 60)), "ex": "".join(ex), "daily": daily, "events": events}


def make_handler(mon):
    guard = AuthGuard()

    class Handler(BaseHTTPRequestHandler):
        server_version = "aedmon"
        sys_version = ""
        timeout = 60

        def log_message(self, fmt, *args):
            pass

        def _authorized(self):
            pw = mon.cfg["web"]["password"]
            if not pw:
                return True
            ip = self.client_address[0]
            if guard.blocked(ip):
                self._send(429, "text/plain", b"Too many wrong passwords. Try again in 5 minutes.")
                return False
            h = self.headers.get("Authorization", "")
            given = ""
            if h.startswith("Basic "):
                try:
                    given = base64.b64decode(h[6:]).decode("utf-8", "replace").split(":", 1)[1]
                except (ValueError, IndexError):
                    given = ""
            if given and hmac.compare_digest(given.encode(), pw.encode()):
                guard.ok(ip)
                return True
            if h:
                guard.failed(ip)
                time.sleep(1)
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="AED Monitor", charset="UTF-8"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False

        def _send(self, code, ctype, data, extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _json(self, obj, code=200):
            self._send(code, "application/json", json.dumps(obj).encode())

        def _body(self):
            n = int(self.headers.get("Content-Length", 0) or 0)
            if n > 100000:
                raise ValueError("body too large")
            data = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("expected an object")
            return data

        def do_GET(self):
            try:
                if self._authorized():
                    self._get()
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
            except Exception:
                log.exception("web GET %s", self.path)
                try:
                    self._send(500, "text/plain", b"internal error")
                except OSError:
                    pass

        def _get(self):
            u = urllib.parse.urlparse(self.path)
            p, qs = u.path, urllib.parse.parse_qs(u.query)

            def num(name, default, lo, hi):
                try:
                    return min(max(float(qs.get(name, [default])[0]), lo), hi)
                except ValueError:
                    return default
            if p == "/":
                self._send(200, "text/html; charset=utf-8", load_page().encode(), {
                    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; "
                    "style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; "
                    "base-uri 'none'; form-action 'none'"})
            elif p.startswith("/ui/"):
                name = p[4:]
                full = os.path.realpath(os.path.join(UI_DIR, name))
                ext = os.path.splitext(full)[1]
                if (not re.fullmatch(r"[A-Za-z0-9_./-]+", name) or ext not in UI_TYPES
                        or not full.startswith(UI_DIR + os.sep) or not os.path.isfile(full)):
                    self._send(404, "text/plain", b"not found")
                else:
                    with open(full, "rb") as f:
                        self._send(200, UI_TYPES[ext], f.read(), {"Cache-Control": "no-cache",
                                                                  "X-Content-Type-Options": "nosniff"})
            elif p == "/api/update/info":
                self._json(mon.updater.info())
            elif p == "/api/state":
                self._json(mon.state())
            elif p == "/api/config":
                self._json(masked(mon.cfg))
            elif p == "/api/history":
                since = time.time() - num("hours", 24, 1, 24 * 31) * 3600
                self._json({"since": since, "minutes": mon.store.minutes(since)})
            elif p == "/api/events":
                self._json(mon.store.events(int(num("limit", 100, 1, 2000)), int(num("offset", 0, 0, 100000)),
                                            qs.get("level", [""])[0], qs.get("q", [""])[0][:60]))
            elif p == "/api/beeps":
                self._json([dict(zip(("ts", "dur", "freq", "rms", "ratio", "gap"), r))
                            for r in mon.store.beeplog(int(num("limit", 500, 1, 5000)))])
            elif p == "/api/beeps.csv":
                rows = ["time,seconds_long,pitch_hz,loudness,tone_strength,gap_since_previous_s"]
                for ts, dur, fq, rms, ratio, gap in reversed(mon.store.beeplog(5000)):
                    rows.append("%s,%s,%s,%s,%s,%s" % (
                        time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)), dur, fq, rms, ratio,
                        "" if gap is None else gap))
                self._send(200, "text/csv; charset=utf-8", "\n".join(rows).encode(),
                           {"Content-Disposition": 'attachment; filename="aed_beeps.csv"'})
            elif p == "/api/meta":
                self._json({"version": VERSION, "status": {k: list(v) for k, v in STATUS.items()},
                            "ranges": RANGES, "defaults": DEFAULT_CONFIG})
            elif p == "/api/system":
                self._json(mon.probe.details(mon.children, mon.state()))
            elif p == "/api/trends":
                self._json(mon.store.trends(num("hours", 24, 1, 24 * 90)))
            elif p in ("/api/report", "/api/report.csv"):
                d = report_data(mon, num("days", 7, 1, 90))
                if p.endswith(".csv"):
                    self._send(200, "text/csv; charset=utf-8", report_csv(d).encode(), {
                        "Content-Disposition": 'attachment; filename="aed_report_%s.csv"' % time.strftime("%Y%m%d")})
                else:
                    self._send(200, "text/html; charset=utf-8", report_html(d).encode(), {
                        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                        "script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"})
            elif p == "/api/diagnostics":
                self._send(200, "text/plain; charset=utf-8", mon.diagnostics_text().encode(),
                           {"Content-Disposition": 'attachment; filename="aed_diagnostics_%s.txt"'
                            % time.strftime("%Y%m%d-%H%M%S")})
            elif p == "/api/snapshots":
                self._json(mon.snapshots())
            elif p.startswith("/snapshots/"):
                name = p.rsplit("/", 1)[1]
                path = os.path.join(mon.snap_dir, name)
                if re.fullmatch(r"[\w-]+\.jpg", name) and os.path.isfile(path):
                    with open(path, "rb") as f:
                        self._send(200, "image/jpeg", f.read())
                else:
                    self._send(404, "text/plain", b"not found")
            elif p == "/snapshot.jpg":
                j = mon.current_jpeg()
                if j:
                    self._send(200, "image/jpeg", j, {"Content-Disposition":
                               'attachment; filename="aed_%s.jpg"' % time.strftime("%Y%m%d-%H%M%S")})
                else:
                    self._send(503, "text/plain", b"no picture yet")
            elif p == "/stream.mjpg":
                self._stream()
            elif p == "/healthz":
                age = mono() - mon.frame_t
                self._send(200 if age < 30 else 503, "text/plain",
                           ("%s frame_age=%.0fs" % (mon.status, age)).encode())
            else:
                self._send(404, "text/plain", b"not found")

        def _stream(self):
            with mon.stream_lock:
                if mon.stream_clients >= 3:
                    return self._send(503, "text/plain", b"too many viewers")
                mon.stream_clients += 1
            try:
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                seen = -1
                while not mon.web_off.is_set():
                    with mon.jpeg_cond:
                        mon.jpeg_cond.wait_for(lambda: mon.jpeg_id != seen, timeout=10)
                        if mon.jpeg_id == seen or not mon.jpeg:
                            continue
                        seen, j = mon.jpeg_id, mon.jpeg
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n"
                                     % len(j) + j + b"\r\n")
            finally:
                with mon.stream_lock:
                    mon.stream_clients -= 1

        def do_POST(self):
            try:
                if self._authorized():
                    self._post()
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
            except Exception:
                log.exception("web POST %s", self.path)
                try:
                    self._send(500, "text/plain", b"internal error")
                except OSError:
                    pass

        def _post(self):
            # custom header: browsers cannot send it cross-site without permission (CSRF)
            if self.headers.get("X-AED") != "1":
                return self._json({"error": "forbidden"}, 403)
            p = urllib.parse.urlparse(self.path).path
            try:
                body = self._body()
            except ValueError:
                return self._json({"error": "bad request"}, 400)
            if p == "/api/config":
                mon.update_config(body)
                self._json({"ok": True, "config": masked(mon.cfg)})
            elif p == "/api/roi":
                roi = valid_roi(body.get("roi"))
                if not roi:
                    return self._json({"ok": False, "error": "invalid box"}, 400)
                mon.set_roi(roi)
                self._json({"ok": True, "roi": mon.cfg["detection"]["roi"]})
            elif p == "/api/find":
                started = mon.start_find(manual=True)
                self._json({"ok": started, "error": "" if started else (
                    "A ZOLL has no flashing light to find. On the Pi run: python3 zolltrain.py find"
                    if is_zoll(mon.cfg) else "Already searching.")})
            elif p in ("/api/update/check", "/api/update/apply", "/api/update/undo"):
                try:
                    if p.endswith("check"):
                        return self._json(dict(mon.updater.check(), ok=True))
                    done = mon.updater.apply() if p.endswith("apply") else mon.updater.undo()
                except Exception as e:
                    return self._json({"ok": False, "error": str(e)})
                if not done:
                    return self._json({"ok": True, "message": "Already up to date."})
                mon.store.event("info", "UPDATE", "%s: now at %s" % (
                    "Updated" if p.endswith("apply") else "Went back", done))
                self._json({"ok": True, "message": "Now at %s. Restarting..." % done, "restart": True})
                mon.restart()
            elif p == "/api/zoom":
                ok, err = mon.zoom(bool(body.get("in")))
                self._json({"ok": ok, "error": err})
            elif p == "/api/rebase":
                mon.rebase_view()
                self._json({"ok": True})
            elif p == "/api/restart":
                mon.store.event("info", "RESTART", "Monitor restarted from the dashboard")
                self._json({"ok": True, "message": "Restarting the monitor..."})
                mon.restart(delay=1.0)
            elif p == "/api/dashboard/off":
                if not mon.web_ctl:
                    return self._json({"ok": False, "error": "The dashboard is set to be always on "
                                       "(Settings > Dashboard & storage)."})
                mon.web_ctl.send("off")
                self._json({"ok": True, "message": "Dashboard switching off..."})
            elif p == "/api/dashboard/keep":
                if not mon.web_ctl:
                    return self._json({"ok": False, "error": "The dashboard is always on."})
                minutes = body.get("minutes")
                mon.web_ctl.send("always" if minutes == "always" else "on",
                                 int(minutes) if str(minutes).isdigit() else 60)
                self._json({"ok": True, "message": "Dashboard kept on."})
            elif p == "/api/test-alert":
                ch = mon.alerter.channels()
                if not ch:
                    return self._json({"ok": False, "error": "No alert channel is enabled."})
                snap = mon.save_snapshot("TEST")
                with mon.lock:
                    st, det = mon.status, mon.detail
                mon.alerter.send(st, det, snap, "TEST")
                self._json({"ok": True, "channels": ch})
            else:
                self._json({"error": "not found"}, 404)

    return Handler


# --------------------------------------------------------------------------
# Dashboard page
# --------------------------------------------------------------------------
PAGE_FILE = os.path.join(HERE, "dashboard.html")
UI_DIR = os.path.realpath(os.path.join(HERE, "ui"))      # the dashboard styles and scripts (only .css and .js are served)
UI_TYPES = {".css": "text/css; charset=utf-8", ".js": "application/javascript; charset=utf-8",
            ".woff2": "font/woff2", ".png": "image/png"}


def load_page():
    """The dashboard is dashboard.html next to this file (read on every visit, so edits show at once)."""
    try:
        with open(PAGE_FILE, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ("<!doctype html><meta charset=utf-8><title>AED Monitor</title><body style='font:16px sans-serif;"
                "padding:2em'><h2>dashboard.html is missing</h2><p>Install the update again:<br><code>cd ~/aed-monitor "
                "&amp;&amp; git checkout dashboard.html</code></p>")


# --------------------------------------------------------------------------
# Service installation
# --------------------------------------------------------------------------
def install_service(cfg_path, data_dir, port):
    if os.geteuid() != 0:
        sys.exit("Run with sudo:  sudo python3 %s --install-service" % os.path.abspath(__file__))
    user = os.environ.get("SUDO_USER") or "root"
    unit = """[Unit]
Description=AED Monitor
After=network-online.target
Wants=network-online.target

[Service]
Type=notify
NotifyAccess=main
User={user}
ExecStart={py} {script} --config {cfg} --data {data}{port}
Restart=always
RestartSec=5
WatchdogSec=90
NoNewPrivileges=yes
# below normal priority: Wi-Fi and SSH must never wait for the camera analysis
Nice=10

[Install]
WantedBy=multi-user.target
""".format(user=user, py=sys.executable, script=os.path.abspath(__file__),
           cfg=os.path.abspath(cfg_path), data=os.path.abspath(data_dir),
           port=(" --port %d" % port) if port else "")
    with open("/etc/systemd/system/aed-monitor.service", "w") as f:
        f.write(unit)
    if user != "root":
        shutil.chown(data_dir, user, user)
        for root, dirs, files in os.walk(data_dir):
            for n in dirs + files:
                shutil.chown(os.path.join(root, n), user, user)
        if os.path.exists(cfg_path):
            shutil.chown(cfg_path, user, user)
    subprocess.run(["systemctl", "disable", "--now", "aedmon"], stderr=subprocess.DEVNULL)
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", "aed-monitor"], check=True)
    subprocess.run(["systemctl", "restart", "aed-monitor"], check=True)
    print("Installed and started aed-monitor.service (old 'aedmon' service turned off).")
    print("  status:  systemctl status aed-monitor")
    print("  logs:    journalctl -u aed-monitor -f")


class DualStackServer(ThreadingHTTPServer):
    """Listens on IPv6 and IPv4 at once (aedpi.local often resolves to IPv6)."""
    address_family = socket.AF_INET6

    def server_bind(self):
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except (AttributeError, OSError):
            pass
        super().server_bind()


def make_server(host, port, handler):
    if host in ("", "::", "0.0.0.0"):
        try:
            return DualStackServer(("::", port), handler)
        except OSError as e:
            if e.errno == 98:          # port busy: report it, do not hide it
                raise
            log.warning("IPv6 not available (%s), using IPv4 only", e)
            host = "0.0.0.0"
    return ThreadingHTTPServer((host, port), handler)


class WebControl:
    """The dashboard is a switch: off until `python3 aedmon.py --dashboard` asks for it.

    The command writes data/dashboard.json; this class (called once a second) opens or
    closes the web server accordingly and reports back in data/dashboard.state. Monitoring,
    alerts and snapshots never depend on the dashboard."""

    def __init__(self, mon, host, port, data_dir):
        self.mon, self.host, self.port = mon, host, port
        self.cmd_file = os.path.join(data_dir, "dashboard.json")
        self.state_file = os.path.join(data_dir, "dashboard.state")
        self.server, self.until, self.seen, self.error = None, None, None, ""
        mon.web_ctl = self
        cmd = self.read()
        if cmd and cmd.get("mode") != "always":    # an old "N minutes" request from before a restart
            try:
                os.remove(self.cmd_file)
            except OSError:
                pass
        mon.web_off.set()

    def read(self):
        try:
            with open(self.cmd_file) as f:
                cmd = json.load(f)
            return cmd if isinstance(cmd, dict) else None
        except (OSError, ValueError):
            return None

    def open(self):
        try:
            server = make_server(self.host, self.port, make_handler(self.mon))
        except OSError as e:
            self.error = "Cannot open port %d (%s)" % (self.port, e.strerror)
            log.error("dashboard: %s", self.error)
            return False
        server.daemon_threads = True
        self.mon.web_off.clear()
        threading.Thread(target=server.serve_forever, daemon=True, name="web").start()
        self.server, self.error = server, ""
        log.info("dashboard ON (port %d)", self.port)
        return True

    def close(self):
        self.mon.web_off.set()               # open live views end themselves
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
            log.info("dashboard OFF")

    def step(self, now):
        cmd = self.read()
        if cmd and cmd.get("t") != self.seen:
            self.seen = cmd.get("t")
            mode = cmd.get("mode")
            if mode == "off":
                self.close()
                self.until = None
            elif mode in ("on", "always"):
                if self.server or self.open():
                    minutes = min(max(int(cmd.get("minutes") or 30), 1), 24 * 60)
                    self.until = None if mode == "always" else now + 60 * minutes
            self.write_state(now)
        elif self.server and self.until is not None and now >= self.until:
            self.close()
            self.until = None
            self.write_state(now)

    def info(self):
        """For the dashboard header: is the dashboard on a timer?"""
        left = None if self.until is None else max(0, int((self.until - mono()) / 60 + 0.99))
        return {"on_demand": True, "minutes_left": left}

    def send(self, mode, minutes=0):
        """The dashboard's own buttons (Keep on / Off): same as  python3 aedmon.py --dashboard ..."""
        cmd = {"t": "%.3f-web" % time.time(), "mode": mode, "minutes": minutes}
        with open(self.cmd_file + ".tmp", "w") as f:
            json.dump(cmd, f)
        os.replace(self.cmd_file + ".tmp", self.cmd_file)

    def write_state(self, now):
        left = None if self.until is None else max(0, int((self.until - now) / 60 + 0.99))
        state = {"t": self.seen, "on": bool(self.server), "minutes_left": left,
                 "port": self.port, "error": self.error}
        tmp = self.state_file + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(state, f)
            os.replace(tmp, self.state_file)
        except OSError:
            log.exception("dashboard state")


def dashboard_command(args):
    """python3 aedmon.py --dashboard [N | off | always]"""
    arg = str(args.dashboard).strip().lower()
    if arg in ("off", "always"):
        mode, minutes = arg, 0
    else:
        try:
            mode, minutes = "on", int(arg)
        except ValueError:
            sys.exit("Use:  --dashboard   or   --dashboard 60   or   --dashboard always   or   --dashboard off")
    cmd = {"t": "%.3f-%d" % (time.time(), os.getpid()), "mode": mode, "minutes": minutes}
    path = os.path.join(args.data, "dashboard.json")
    with open(path + ".tmp", "w") as f:
        json.dump(cmd, f)
    os.replace(path + ".tmp", path)
    state = {}
    for _ in range(30):                       # the monitor answers within a second or two
        time.sleep(1)
        try:
            with open(os.path.join(args.data, "dashboard.state")) as f:
                state = json.load(f)
        except (OSError, ValueError):
            continue
        if state.get("t") == cmd["t"]:
            break
    else:
        sys.exit("The monitor did not answer. Is it running?  systemctl status aed-monitor")
    if state.get("error"):
        sys.exit("Could not switch the dashboard on: " + state["error"])
    if not state.get("on"):
        print("Dashboard is OFF.")
        return
    left = state.get("minutes_left")
    print("Dashboard is ON %s." % ("until you switch it off (--dashboard off)" if left is None else
                                   "for %d minutes (then it switches off by itself)" % left))
    try:
        with open(args.config) as f:
            bound = json.load(f)["web"].get("host", "")
    except (OSError, ValueError, KeyError):
        bound = ""
    if bound in ("127.0.0.1", "localhost", "::1"):      # secure-access.sh is on: only the Tailscale HTTPS address works
        try:
            dns = json.loads(subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True,
                                            timeout=5).stdout)["Self"]["DNSName"].rstrip(".")
            print("  https://%s/   (encrypted, through Tailscale)" % dns)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            print("  Open the https://...ts.net address (see: tailscale serve status)")
        try:
            with open(args.config) as f:
                print("Password:", json.load(f)["web"]["password"] or "(none)", "  (any user name)")
        except (OSError, ValueError, KeyError):
            pass
        return
    names = [socket.gethostname()]
    for cmdline in (["tailscale", "ip", "-4"], ["hostname", "-I"]):
        try:
            out = subprocess.run(cmdline, capture_output=True, text=True, timeout=5).stdout.split()
            names += [a for a in out if "." in a and ":" not in a][:2]
        except (OSError, subprocess.SubprocessError):
            pass
    for n in dict.fromkeys(names):
        print("  http://%s:%d" % (n, state["port"]))
    try:
        with open(args.config) as f:
            print("Password:", json.load(f)["web"]["password"] or "(none)", "  (any user name)")
    except (OSError, ValueError, KeyError):
        pass


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="AED status light monitor")
    ap.add_argument("--config", default=os.path.join(HERE, "aedmon_config.json"))
    ap.add_argument("--data", default=os.path.join(HERE, "data"), help="database, logs, snapshots")
    ap.add_argument("--port", type=int, help="dashboard port (overrides config)")
    ap.add_argument("--demo", action="store_true", help="simulated AED, no camera needed")
    ap.add_argument("--dashboard", nargs="?", const="30", metavar="MINUTES|off|always",
                    help="switch the dashboard on (default 30 minutes), on for good, or off")
    ap.add_argument("--show-password", action="store_true", help="print the dashboard password")
    ap.add_argument("--install-service", action="store_true", help="start on boot (needs sudo)")
    ap.add_argument("--update", action="store_true", help="install the newest version from GitHub")
    ap.add_argument("--rollback", action="store_true", help="go back to the version before the last update")
    ap.add_argument("--enroll", metavar="URL", help="register this Pi with the central platform (needs --token)")
    ap.add_argument("--token", help="one-time enrolment code from the platform, with --enroll")
    ap.add_argument("--force", action="store_true", help="with --update: overwrite files edited on the Pi")
    args = ap.parse_args()

    os.makedirs(args.data, exist_ok=True)
    if args.install_service:
        return install_service(args.config, args.data, args.port)
    if args.update or args.rollback:
        up = Updater(args.data)
        try:
            if args.update:
                st = up.check()
                if not st["behind"]:
                    print("You already have the newest version.")
                    return
                print("%d new change(s):" % st["behind"])
                for c in st["changes"]:
                    print("  " + c)
                done = up.apply(force=args.force)
            else:
                done = up.undo()
        except Exception as e:
            sys.exit("Update failed: %s" % e)
        print("Now at: %s" % done)
        print("Restart the monitor to use it:\n"
              "  service:  sudo systemctl restart aed-monitor\n"
              "  test run: pkill -f aedmon.py; nohup python3 aedmon.py > run.log 2>&1 &")
        return
    if args.enroll:
        if not args.token:
            sys.exit("--enroll needs --token CODE (create the code on the platform: Configuration > cabinet > Enrolment code)")
        import centralagent
        resp = centralagent.enroll(args.enroll, args.token, args.config, VERSION, socket.gethostname())
        print("Enrolled as cabinet '%s'. Restart the monitor to start reporting:\n  sudo systemctl restart aed-monitor" % resp["cabinet"])
        return
    if args.dashboard is not None:
        return dashboard_command(args)
    if args.show_password:
        try:
            with open(args.config) as f:
                print("Dashboard password:", json.load(f)["web"]["password"] or "(none)")
        except (OSError, ValueError, KeyError):
            print("No password yet. Start the monitor once to create one.")
        return

    # only one copy may run: two would fight over the camera
    lock = open(os.path.join(args.data, "aedmon.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("AED Monitor is already running (maybe as the aed-monitor service).\n"
                 "Stop it first:  sudo systemctl stop aed-monitor")

    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.handlers.RotatingFileHandler(os.path.join(args.data, "aedmon.log"),
                                              maxBytes=1_000_000, backupCount=3)
    sh = logging.StreamHandler()
    for h in (fh, sh):
        h.setFormatter(fmt)
        log.addHandler(h)
    log.setLevel(logging.INFO)

    up = Updater(args.data)
    if up.guard_startup():                     # new version kept failing: old one restored
        lock.close()
        os.execv(sys.executable, [sys.executable] + sys.argv)
    try:
        mon = Monitor(args.config, args.data, demo=args.demo)
    except Exception:
        if up.pending():                       # crashed right after an update: go back
            log.exception("start-up failed after an update")
            with open(up.pending_file) as f:
                up.rollback_to(json.load(f)["prev"])
            lock.close()
            os.execv(sys.executable, [sys.executable] + sys.argv)
        raise
    if not mon.cfg["web"]["password"]:
        # TEMPORARY owner decision (2026-11-21): same first-start password on every unit until --set-password exists.
        mon.cfg["web"]["password"] = TEMP_DEFAULT_PASSWORD
        print("\n  Dashboard password set to the temporary default (change it soon).\n", flush=True)
    if False:
        alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
        mon.cfg["web"]["password"] = "-".join("".join(secrets.choice(alphabet) for _ in range(4))
                                              for _ in range(3))
        print("\n" + "=" * 60 + "\n  Dashboard password created:  %s\n"
              "  (any user name). Show it again with:  python3 aedmon.py --show-password\n"
              % mon.cfg["web"]["password"] + "=" * 60 + "\n", flush=True)
    mon.save_config()
    port = args.port or mon.cfg["web"]["port"]
    host = mon.cfg["web"]["host"]
    on_demand = mon.cfg["web"]["on_demand"] and not args.demo
    server = None
    if not on_demand:
        try:
            server = make_server(host, port, make_handler(mon))
        except OSError as e:
            sys.exit("Cannot open port %d (%s).\nSomething else is using it. Find it with:  "
                     "sudo ss -ltnp | grep %d\nor start on another port:  python3 aedmon.py --port %d"
                     % (port, e.strerror, port, port + 1))
        server.daemon_threads = True
    mon.start()
    log.info("AED Monitor %s started%s. Dashboard: %s", VERSION, " (demo)" if args.demo else "",
             "http://<this-pi>:%d" % port if server else "off - switch it on with: python3 aedmon.py --dashboard")
    mon.alerter.notice("start", "info", "Monitor started",
                       "AED Monitor is running. If you get this unexpectedly, "
                       "the Pi restarted (power cut or crash).", cooldown=600)
    try:
        if server:
            server.serve_forever()
        else:
            ctl = WebControl(mon, host, port, args.data)
            while True:
                time.sleep(1)
                ctl.step(mono())
    except KeyboardInterrupt:
        log.info("stopped")


if __name__ == "__main__":
    main()
