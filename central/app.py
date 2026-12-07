"""AED Central server: HTTP wrapper, background scheduler and command line.

    python3 aedcentral.py --init --org "My Company" --admin you@example.com   (once; prints a password)
    python3 aedcentral.py                                                      (run the server)
"""
import argparse
import json
import logging
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import VERSION, alerts, backup, live, notify, retention, security
from .api import App, CLIP_LIMIT, IMAGE_LIMIT, JSON_LIMIT, SNAP_LIMIT
from .db import Database, relocate_files

log = logging.getLogger("central")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_config(path):
    cfg = {"host": "127.0.0.1", "port": 8090, "data_dir": os.path.join(HERE, "central_data"), "allow_insecure": False,
           "trust_proxy": True, "smtp": {}, "backup_hours": 24, "backup_keep": backup.KEEP, "self_watchdog": True}
    if path and os.path.exists(path):
        with open(path) as f:
            cfg.update(json.load(f))
    env = os.environ
    if env.get("PORT") and not env.get("AEDC_PORT"):        # hosting platforms such as Render give the port in PORT
        cfg["port"], cfg["host"] = int(env["PORT"]), env.get("AEDC_HOST", "0.0.0.0")
    for name, key in (("AEDC_HOST", "host"), ("AEDC_PORT", "port"), ("AEDC_DATA", "data_dir")):
        if env.get(name):
            cfg[key] = int(env[name]) if key == "port" else env[name]
    smtp = dict(cfg.get("smtp") or {})                      # e-mail settings can come from the platform's secret variables
    for name, key in (("AEDC_SMTP_HOST", "host"), ("AEDC_SMTP_PORT", "port"), ("AEDC_SMTP_USER", "user"),
                      ("AEDC_SMTP_PASSWORD", "password"), ("AEDC_SMTP_FROM", "from")):
        if env.get(name):
            smtp[key] = int(env[name]) if key == "port" else env[name]
    cfg["smtp"] = smtp
    return cfg


def init_org(db, org_name, email, password=None, now=None):
    """Create the first organisation with one admin. Returns (org_id, password)."""
    now = now or time.time()
    password = password or secrets.token_urlsafe(12) + "A1"
    cur = db.run("INSERT INTO organisations(name,created_at) VALUES(?,?)", (org_name, now))
    alerts.seed_rules(db, cur.lastrowid)
    db.run("INSERT INTO users(org_id,email,name,password_hash,role,created_at) VALUES(?,?,?,?,?,?)",
           (cur.lastrowid, email.strip().lower(), "Administrator", security.hash_password(password), "admin", now))
    return cur.lastrowid, password


class Scheduler(threading.Thread):
    """Once a minute: missed-report and expiry checks, notification delivery. Daily: retention."""

    def __init__(self, db, smtp, data_dir=".", backup_hours=0, backup_keep=backup.KEEP, **senders):
        super().__init__(daemon=True, name="scheduler")
        self.db, self.smtp, self.last_purge, self.senders, self.data_dir = db, smtp, 0, senders, data_dir   # senders: webhook=, mail= (tests)
        self.backup_hours, self.backup_keep = backup_hours, backup_keep

    def tick(self, now=None):
        now = now or time.time()
        alerts.evaluate_schedule(self.db, now)
        notify.deliver_pending(self.db, self.smtp, now, **self.senders)
        security.purge_sessions(self.db, now)
        live.purge_expired(self.db, now)
        live.purge_pictures(self.data_dir, now)
        self.db.run("INSERT INTO meta(key,value) VALUES('last_tick',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(now),))
        if now - self.last_purge > 86400:
            self.last_purge = now
            log.info("retention: %s", retention.purge(self.db, now))
        if self.backup_hours and backup.due(self.db, now, self.backup_hours * 3600):
            try:
                backup.make(self.db, self.data_dir, now, self.backup_keep)
            except Exception:
                log.exception("database backup")

    def run(self):
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("scheduler")
            time.sleep(60)


def sd_notify(msg):
    """Tell systemd we are alive (Type=notify with WatchdogSec). Does nothing outside systemd."""
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    import socket
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        s.connect("\0" + addr[1:] if addr.startswith("@") else addr)
        s.sendall(msg.encode())
        s.close()
    except OSError:
        pass


class Watchdog(threading.Thread):
    """Checks every 15 s that the web server answers and the scheduler ticks. Healthy: feeds the systemd watchdog.
    Unhealthy for about a minute: exits with code 70, so systemd, the Windows start script or any supervisor
    starts a fresh copy. A crash already ends the process; this catches a hang."""
    EXIT = 70

    def __init__(self, db, port, host="127.0.0.1", fails_allowed=4, interval=15, probe=None, exit_fn=None):
        super().__init__(daemon=True, name="watchdog")
        self.db, self.port, self.fails_allowed, self.interval = db, port, fails_allowed, interval
        self.host = "127.0.0.1" if host in ("", "0.0.0.0") else "::1" if host == "::" else host
        self.fails, self.started = 0, time.time()
        self.probe = probe or self._probe
        self.exit_fn = exit_fn or (lambda: os._exit(self.EXIT))

    def _probe(self):
        import urllib.request
        h = "[%s]" % self.host if ":" in self.host else self.host
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # never via a proxy
        with opener.open("http://%s:%d/healthz" % (h, self.port), timeout=10) as r:
            return r.status == 200

    def healthy(self, now=None):
        now = now or time.time()
        try:
            web = self.probe()
        except Exception:
            web = False
        r = self.db.one("SELECT value FROM meta WHERE key='last_tick'")
        sched = (r is not None and now - float(r["value"]) < 180) or now - self.started < 180
        return web and sched

    def check(self, now=None):
        if self.healthy(now):
            self.fails = 0
            sd_notify("WATCHDOG=1")
            return True
        self.fails += 1
        log.warning("watchdog: server not healthy (%d of %d)", self.fails, self.fails_allowed)
        if self.fails >= self.fails_allowed:
            log.error("watchdog: server stuck, exiting so it is restarted")
            logging.shutdown()
            self.exit_fn()
        return False

    def run(self):
        while True:
            time.sleep(self.interval)
            self.check()


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AEDCentral"
        protocol_version = "HTTP/1.1"

        def _go(self):
            n = int(self.headers.get("Content-Length") or 0)
            limit = (CLIP_LIMIT if self.path.startswith("/api/v1/device/clips") else
                     SNAP_LIMIT if self.path.startswith("/api/v1/device/snapshots") else
                     IMAGE_LIMIT if "/image/" in self.path else JSON_LIMIT)
            if n > limit:
                self.send_error(413)
                return
            body = self.rfile.read(n) if n else b""
            code, headers, data = app.handle(self.command, self.path, dict(self.headers.items()), body,
                                             self.client_address[0])
            self.send_response(code)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_DELETE = _go

        def log_message(self, fmt, *a):
            log.info("%s %s", self.address_string(), fmt % a)
    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(description="AED Central fleet server")
    ap.add_argument("--config", default=os.path.join(HERE, "central_config.json"))
    ap.add_argument("--init", action="store_true", help="create the first organisation and administrator")
    ap.add_argument("--org", default="My organisation")
    ap.add_argument("--admin", help="e-mail of the first administrator")
    ap.add_argument("--insecure-dev", action="store_true", help="allow plain HTTP (local testing only)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(args.config)
    if args.insecure_dev:
        cfg["allow_insecure"] = True
    os.makedirs(cfg["data_dir"], exist_ok=True)
    backup.restore_pending(cfg["data_dir"])
    db = Database(os.path.join(cfg["data_dir"], "central.db"))
    if args.init:
        if not args.admin:
            sys.exit("--init needs --admin you@example.com")
        if db.one("SELECT 1 FROM organisations"):
            sys.exit("Already initialised. Add users in the web page (Admin).")
        _, pw = init_org(db, args.org, args.admin)
        print("Organisation created.\n  Login:    %s\n  Password: %s\nChange it after the first login." % (args.admin, pw))
        return
    if not db.one("SELECT 1 FROM organisations") and os.environ.get("AEDC_ADMIN_EMAIL"):
        # hosts without a shell (Render): the first administrator comes from the settings; set
        # AEDC_ADMIN_PASSWORD (12+ characters), or a generated password is written once to the log
        if 0 < len(os.environ.get("AEDC_ADMIN_PASSWORD", "")) < security.MIN_PASSWORD:
            sys.exit("AEDC_ADMIN_PASSWORD must have at least %d characters" % security.MIN_PASSWORD)
        _, pw = init_org(db, os.environ.get("AEDC_ORG") or args.org, os.environ["AEDC_ADMIN_EMAIL"], os.environ.get("AEDC_ADMIN_PASSWORD") or None)
        log.warning("first organisation created; administrator %s%s", os.environ["AEDC_ADMIN_EMAIL"],
                    "" if os.environ.get("AEDC_ADMIN_PASSWORD") else ", password " + pw + " (change it after logging in)")
    if not db.one("SELECT 1 FROM organisations"):
        sys.exit("No organisation yet. Run:  python3 aedcentral.py --init --org \"Name\" --admin you@example.com")
    moved = relocate_files(db, cfg["data_dir"])
    if moved:
        log.info("data folder moved: %d picture and clip paths updated", moved)
    app = App(db, cfg["data_dir"], cfg)
    Scheduler(db, cfg["smtp"], cfg["data_dir"], cfg["backup_hours"], cfg["backup_keep"]).start()
    srv = ThreadingHTTPServer((cfg["host"], cfg["port"]), make_handler(app))
    srv.daemon_threads = True
    log.info("AED Central %s on http://%s:%d (put HTTPS in front of it)", VERSION, cfg["host"], cfg["port"])
    if cfg["self_watchdog"]:
        Watchdog(db, cfg["port"], cfg["host"]).start()
    sd_notify("READY=1")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
