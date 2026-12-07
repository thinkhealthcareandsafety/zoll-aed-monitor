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

from . import VERSION, alerts, live, notify, retention, security
from .api import App, CLIP_LIMIT, IMAGE_LIMIT, JSON_LIMIT, SNAP_LIMIT
from .db import Database

log = logging.getLogger("central")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_config(path):
    cfg = {"host": "127.0.0.1", "port": 8090, "data_dir": os.path.join(HERE, "central_data"), "allow_insecure": False,
           "trust_proxy": True, "smtp": {}}
    if path and os.path.exists(path):
        with open(path) as f:
            cfg.update(json.load(f))
    for env, key in (("AEDC_HOST", "host"), ("AEDC_PORT", "port"), ("AEDC_DATA", "data_dir")):
        if os.environ.get(env):
            cfg[key] = int(os.environ[env]) if key == "port" else os.environ[env]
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

    def __init__(self, db, smtp, data_dir=".", **senders):
        super().__init__(daemon=True, name="scheduler")
        self.db, self.smtp, self.last_purge, self.senders, self.data_dir = db, smtp, 0, senders, data_dir   # senders: webhook=, mail= (tests)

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

    def run(self):
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("scheduler")
            time.sleep(60)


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
    db = Database(os.path.join(cfg["data_dir"], "central.db"))
    if args.init:
        if not args.admin:
            sys.exit("--init needs --admin you@example.com")
        if db.one("SELECT 1 FROM organisations"):
            sys.exit("Already initialised. Add users in the web page (Admin).")
        _, pw = init_org(db, args.org, args.admin)
        print("Organisation created.\n  Login:    %s\n  Password: %s\nChange it after the first login." % (args.admin, pw))
        return
    if not db.one("SELECT 1 FROM organisations"):
        sys.exit("No organisation yet. Run:  python3 aedcentral.py --init --org \"Name\" --admin you@example.com")
    app = App(db, cfg["data_dir"], cfg)
    Scheduler(db, cfg["smtp"], cfg["data_dir"]).start()
    srv = ThreadingHTTPServer((cfg["host"], cfg["port"]), make_handler(app))
    srv.daemon_threads = True
    log.info("AED Central %s on http://%s:%d (put HTTPS in front of it)", VERSION, cfg["host"], cfg["port"])
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
