"""SQLite schema and connection helper. Every row that belongs to a customer carries org_id, and every
reading, event, clip and alert carries cabinet_id, so data is always attributable to one cabinet."""
import json
import os
import sqlite3
import threading
import time

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS organisations(
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, created_at REAL NOT NULL,
    settings_json TEXT NOT NULL DEFAULT '{}',      -- retention, notifications, thresholds
    default_config_json TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES organisations(id),
    email TEXT NOT NULL, name TEXT NOT NULL DEFAULT '', password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('viewer','operator','admin')),
    active INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL, last_login REAL,
    failed INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0,
    UNIQUE(email));
CREATE TABLE IF NOT EXISTS sessions(
    token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    csrf TEXT NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL, ip TEXT);
CREATE TABLE IF NOT EXISTS sites(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES organisations(id),
    name TEXT NOT NULL, address TEXT NOT NULL DEFAULT '', timezone TEXT NOT NULL DEFAULT 'UTC',
    notes TEXT NOT NULL DEFAULT '', config_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL, updated_at REAL NOT NULL, UNIQUE(org_id, name));
CREATE TABLE IF NOT EXISTS cabinets(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES organisations(id),
    site_id INTEGER NOT NULL REFERENCES sites(id),
    name TEXT NOT NULL, location TEXT NOT NULL DEFAULT '', aed_model TEXT NOT NULL DEFAULT '',
    aed_serial TEXT NOT NULL DEFAULT '', pads_expiry TEXT NOT NULL DEFAULT '', battery_expiry TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',          -- cabinet overrides of the effective device config
    config_version INTEGER NOT NULL DEFAULT 1,       -- bumped whenever the effective config may have changed
    maintenance_until REAL NOT NULL DEFAULT 0,       -- alerts are held back until then
    created_at REAL NOT NULL, updated_at REAL NOT NULL, UNIQUE(org_id, site_id, name));
CREATE TABLE IF NOT EXISTS groups(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL REFERENCES organisations(id),
    name TEXT NOT NULL, UNIQUE(org_id, name));
CREATE TABLE IF NOT EXISTS cabinet_groups(
    cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES groups(id) ON DELETE CASCADE, PRIMARY KEY(cabinet_id, group_id));
CREATE TABLE IF NOT EXISTS enrollment_tokens(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE, expires_at REAL NOT NULL, used_at REAL, created_by INTEGER, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS devices(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    key_hash TEXT NOT NULL UNIQUE, key_prefix TEXT NOT NULL, enrolled_at REAL NOT NULL, revoked_at REAL,
    fw_version TEXT NOT NULL DEFAULT '', hw_info TEXT NOT NULL DEFAULT '', last_ip TEXT NOT NULL DEFAULT '',
    clock_skew REAL NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS devices_active ON devices(cabinet_id) WHERE revoked_at IS NULL;
CREATE TABLE IF NOT EXISTS cabinet_state(           -- the current picture of each cabinet, rewritten by ingestion
    cabinet_id INTEGER PRIMARY KEY REFERENCES cabinets(id) ON DELETE CASCADE, org_id INTEGER NOT NULL,
    last_contact REAL, last_report_at REAL, last_period_end REAL, status TEXT, status_level TEXT, detail TEXT,
    door TEXT, temp REAL, humidity REAL, ready_share REAL, cpu_temp REAL, wifi REAL,
    pads_days INTEGER, battery_days INTEGER, config_version_seen INTEGER, fw_version TEXT);
CREATE TABLE IF NOT EXISTS reports(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    report_id TEXT NOT NULL, received_at REAL NOT NULL, period_start REAL, period_end REAL NOT NULL, sent_at REAL,
    buffered INTEGER NOT NULL DEFAULT 0, urgent INTEGER NOT NULL DEFAULT 0,
    UNIQUE(cabinet_id, report_id));
CREATE TABLE IF NOT EXISTS readings(                -- one row per report: the history shown on the cabinet page
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    report_pk INTEGER NOT NULL REFERENCES reports(id) ON DELETE CASCADE, ts REAL NOT NULL,
    status TEXT, ready_share REAL, temp_avg REAL, temp_min REAL, temp_max REAL, hum_avg REAL, hum_max REAL,
    cpu_temp REAL, cpu REAL, mem REAL, wifi REAL, beeps INTEGER, door TEXT, audio_rms REAL);
CREATE INDEX IF NOT EXISTS readings_cab_ts ON readings(cabinet_id, ts);
CREATE TABLE IF NOT EXISTS events(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    ts REAL NOT NULL, level TEXT NOT NULL, code TEXT NOT NULL DEFAULT '', message TEXT NOT NULL,
    device_event_id INTEGER, UNIQUE(cabinet_id, device_event_id));
CREATE INDEX IF NOT EXISTS events_cab_ts ON events(cabinet_id, ts);
CREATE TABLE IF NOT EXISTS clips(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    clip_id TEXT NOT NULL, reason TEXT NOT NULL, started_at REAL NOT NULL, duration REAL, frames INTEGER,
    size INTEGER NOT NULL, path TEXT NOT NULL, created_at REAL NOT NULL, UNIQUE(cabinet_id, clip_id));
CREATE TABLE IF NOT EXISTS alerts(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    rule TEXT NOT NULL, severity TEXT NOT NULL CHECK(severity IN ('info','warning','critical')),
    state TEXT NOT NULL DEFAULT 'open' CHECK(state IN ('open','acknowledged','resolved')),
    title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', opened_at REAL NOT NULL, last_seen_at REAL NOT NULL,
    acknowledged_by INTEGER, acknowledged_at REAL, ack_note TEXT NOT NULL DEFAULT '',
    resolved_by INTEGER, resolved_at REAL, resolved_how TEXT, last_notified_at REAL, notified_severity TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS alerts_one_active ON alerts(cabinet_id, rule) WHERE state != 'resolved';
CREATE INDEX IF NOT EXISTS alerts_org_state ON alerts(org_id, state, opened_at);
CREATE TABLE IF NOT EXISTS alert_rules(              -- reading thresholds; cabinet_id NULL = organisation default
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER REFERENCES cabinets(id) ON DELETE CASCADE,
    metric TEXT NOT NULL, op TEXT NOT NULL CHECK(op IN ('>','<')), threshold REAL NOT NULL,
    severity TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, UNIQUE(org_id, cabinet_id, metric, op, severity));
CREATE TABLE IF NOT EXISTS commands(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    type TEXT NOT NULL, args_json TEXT NOT NULL DEFAULT '{}',
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','delivered','done','failed','expired')),
    batch TEXT, created_by INTEGER, created_at REAL NOT NULL, expires_at REAL NOT NULL,
    delivered_at REAL, finished_at REAL, result TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS commands_cab ON commands(cabinet_id, state);
CREATE TABLE IF NOT EXISTS notifications(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, alert_id INTEGER, channel TEXT NOT NULL, kind TEXT NOT NULL,
    payload_json TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
    next_try REAL NOT NULL, created_at REAL NOT NULL, sent_at REAL, error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS audit_log(
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, ts REAL NOT NULL, actor TEXT NOT NULL,
    user_id INTEGER, action TEXT NOT NULL, target_type TEXT NOT NULL DEFAULT '', target_id INTEGER,
    before_json TEXT, after_json TEXT, ip TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS audit_org_ts ON audit_log(org_id, ts);
"""

DEFAULT_ORG_SETTINGS = {
    "retention_days": {"readings": 365, "events": 180, "clips": 30, "resolved_alerts": 365,
                       "audit": 0, "commands": 90, "snapshots": 90},
    "max_snapshots_per_cabinet": 500,          # 0 = keep forever
    "offline_grace_minutes": 5,
    "notify": {"webhook_url": "", "emails": [], "send_recovery": True, "repeat_hours": 4, "min_severity": "warning"},
}


# Additive migrations (version 2): new tables and columns only, nothing existing is changed.
SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS snapshots(          -- status-change pictures uploaded by the Pi
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    name TEXT NOT NULL, ts REAL NOT NULL, tag TEXT NOT NULL DEFAULT '', device_event_id INTEGER,
    size INTEGER NOT NULL, path TEXT NOT NULL, created_at REAL NOT NULL, UNIQUE(cabinet_id, name));
CREATE INDEX IF NOT EXISTS snapshots_cab_ts ON snapshots(cabinet_id, ts);
CREATE TABLE IF NOT EXISTS site_images(        -- optional site photo and floor plan (admin upload)
    site_id INTEGER NOT NULL REFERENCES sites(id) ON DELETE CASCADE, kind TEXT NOT NULL CHECK(kind IN('photo','floorplan')),
    org_id INTEGER NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, path TEXT NOT NULL, updated_at REAL NOT NULL,
    PRIMARY KEY(site_id, kind));
CREATE TABLE IF NOT EXISTS live_leases(        -- a user is watching this cabinet: the Pi should push sensor data
    cabinet_id INTEGER PRIMARY KEY REFERENCES cabinets(id) ON DELETE CASCADE, org_id INTEGER NOT NULL,
    until REAL NOT NULL, requested_by INTEGER);
CREATE TABLE IF NOT EXISTS live_state(         -- the latest pushed sensor snapshot
    cabinet_id INTEGER PRIMARY KEY REFERENCES cabinets(id) ON DELETE CASCADE, org_id INTEGER NOT NULL,
    ts REAL NOT NULL, data_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS live_samples(       -- short history for sparklines (about 15 minutes)
    id INTEGER PRIMARY KEY, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE, ts REAL NOT NULL,
    t REAL, h REAL, rms REAL, cpu_temp REAL, cpu REAL, mem REAL, wifi REAL, beeps INTEGER);
CREATE INDEX IF NOT EXISTS live_samples_cab ON live_samples(cabinet_id, ts);
CREATE TABLE IF NOT EXISTS maintenance_log(    -- visits, tasks and notes (Phase 2a)
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    ts REAL NOT NULL, kind TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', due_date TEXT NOT NULL DEFAULT '',
    done INTEGER NOT NULL DEFAULT 0, user_id INTEGER);
CREATE INDEX IF NOT EXISTS maint_cab ON maintenance_log(cabinet_id, ts);
CREATE TABLE IF NOT EXISTS camera_sessions(    -- "View Live Camera": one session per user, 30 s once the first picture arrives
    user_id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, cabinet_id INTEGER NOT NULL REFERENCES cabinets(id) ON DELETE CASCADE,
    requested_at REAL NOT NULL, started_at REAL, until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS call_contacts(      -- central call list (Phase 2d); emergency numbers are refused on save
    id INTEGER PRIMARY KEY, org_id INTEGER NOT NULL, site_id INTEGER REFERENCES sites(id) ON DELETE CASCADE,
    name TEXT NOT NULL, target TEXT NOT NULL, position INTEGER NOT NULL DEFAULT 0);
"""
V2_COLUMNS = [("sites", "contacts_json", "TEXT NOT NULL DEFAULT '[]'"),
              ("events", "snapshot", "TEXT NOT NULL DEFAULT ''"),
              ("cabinet_state", "audio_listening", "INTEGER"),
              ("alerts", "false_alarm", "INTEGER NOT NULL DEFAULT 0"),
              ("sites", "lat", "REAL"),                  # map position (WGS84), both NULL when not set
              ("sites", "lon", "REAL")]


class Database:
    """One SQLite file, one connection per thread (WAL mode), plain SQL."""

    def __init__(self, path):
        self.path = path
        self._local = threading.local()
        if path != ":memory:" and os.path.dirname(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
        c = self.conn
        c.executescript(SCHEMA)
        c.executescript(SCHEMA_V2)
        for table, col, decl in V2_COLUMNS:
            if col not in [r["name"] for r in c.execute("PRAGMA table_info(%s)" % table)]:
                c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, decl))
        c.execute("UPDATE meta SET value=? WHERE key='schema_version'", (str(SCHEMA_VERSION),))
        c.execute("INSERT OR IGNORE INTO meta(key,value) VALUES('schema_version',?)", (str(SCHEMA_VERSION),))
        c.commit()

    @property
    def conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            target = self.path
            c = sqlite3.connect(target, timeout=15)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            if self.path != ":memory:":
                c.execute("PRAGMA journal_mode=WAL")
                c.execute("PRAGMA synchronous=NORMAL")
            self._local.c = c
        return c

    def q(self, sql, args=()):
        return self.conn.execute(sql, args).fetchall()

    def one(self, sql, args=()):
        return self.conn.execute(sql, args).fetchone()

    def run(self, sql, args=()):
        cur = self.conn.execute(sql, args)
        self.conn.commit()
        return cur

    def tx(self):
        return _Tx(self.conn)


class _Tx:
    def __init__(self, c):
        self.c = c

    def __enter__(self):
        self.c.execute("BEGIN IMMEDIATE")
        return self.c

    def __exit__(self, et, ev, tb):
        if et:
            self.c.rollback()
        else:
            self.c.commit()
        return False


def jloads(s, default=None):
    try:
        return json.loads(s) if s else (default if default is not None else {})
    except ValueError:
        return default if default is not None else {}


def org_settings(db, org_id):
    row = db.one("SELECT settings_json FROM organisations WHERE id=?", (org_id,))
    s = json.loads(json.dumps(DEFAULT_ORG_SETTINGS))
    if row:
        _merge(s, jloads(row["settings_json"]))
    return s


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        elif k in base:
            base[k] = v
    return base


def audit(db, org_id, actor, action, target_type="", target_id=None, before=None, after=None, user_id=None, ip="",
          now=None):
    db.run("INSERT INTO audit_log(org_id,ts,actor,user_id,action,target_type,target_id,before_json,after_json,ip) "
           "VALUES(?,?,?,?,?,?,?,?,?,?)",
           (org_id, now or time.time(), actor, user_id, action, target_type, target_id,
            json.dumps(before, sort_keys=True) if before is not None else None,
            json.dumps(after, sort_keys=True) if after is not None else None, ip))


FILE_TABLES = (("snapshots", "snapshots"), ("clips", "clips"), ("site_images", "site_images"))


def relocate_files(db, data_dir):
    """Stored file paths are absolute. After the data folder moved (another folder, or Windows to Linux), point them
    at the same file under the current data folder. Only rows whose file is missing are touched. Returns the count."""
    fixed = 0
    for table, folder in FILE_TABLES:
        for r in db.q("SELECT rowid AS rid, path FROM %s" % table):
            if os.path.isfile(r["path"]):
                continue
            p = r["path"].replace("\\", "/")
            i = p.rfind("/%s/" % folder)
            if i < 0:
                continue
            new = os.path.join(data_dir, *p[i + 1:].split("/"))
            if os.path.isfile(new):
                db.run("UPDATE %s SET path=? WHERE rowid=?" % table, (new, r["rid"]))
                fixed += 1
    return fixed
