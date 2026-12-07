"""Shared fixtures for the central-server tests (no network, no Raspberry Pi)."""
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from central import security  # noqa: E402
from central.api import App  # noqa: E402
from central.app import init_org  # noqa: E402
from central.db import Database  # noqa: E402

security.hash_password.__defaults__ = (2 ** 10,)      # fast password hashing in tests only

T0 = 1_800_000_000.0           # a fixed "now" for deterministic tests
PW = "correct horse battery"


class CentralCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(os.path.join(self.tmp.name, "c.db"))
        self.app = App(self.db, self.tmp.name, {"allow_insecure": True})
        self.org, _ = init_org(self.db, "Org A", "admin@a.test", PW, T0)
        self.sessions = {}

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    # ---- users and requests ----
    def add_user(self, email, role, org=None):
        self.db.run("INSERT INTO users(org_id,email,name,password_hash,role,created_at) VALUES(?,?,?,?,?,?)",
                    (org or self.org, email, "", security.hash_password(PW, 2 ** 10), role, T0))

    def login(self, email="admin@a.test", now=T0):
        code, h, body = self.app.handle("POST", "/api/login", {}, json.dumps({"email": email, "password": PW}).encode(), "1.1.1.1", now)
        self.assertEqual(code, 200, body)
        cookie = h["Set-Cookie"].split(";")[0]
        self.sessions[email] = (cookie, json.loads(body)["csrf"])
        return email

    def api(self, method, path, data=None, as_user="admin@a.test", now=T0, expect=200):
        if as_user not in self.sessions:
            self.login(as_user, now)
        cookie, csrf = self.sessions[as_user]
        body = json.dumps(data).encode() if data is not None else b""
        code, h, out = self.app.handle(method, path, {"Cookie": cookie, "X-CSRF-Token": csrf}, body, "1.1.1.1", now)
        self.assertEqual(code, expect, out[:300])
        return json.loads(out) if h["Content-Type"] == "application/json" else out

    # ---- fleet setup ----
    def make_cabinet(self, name="Cab 1", site="Site 1", org=None, **extra):
        org = org or self.org
        s = self.db.one("SELECT id FROM sites WHERE org_id=? AND name=?", (org, site))
        sid = s["id"] if s else self.db.run("INSERT INTO sites(org_id,name,created_at,updated_at) VALUES(?,?,?,?)",
                                            (org, site, T0, T0)).lastrowid
        cid = self.db.run("INSERT INTO cabinets(org_id,site_id,name,created_at,updated_at) VALUES(?,?,?,?,?)",
                          (org, sid, name, T0, T0)).lastrowid
        for k, v in extra.items():
            self.db.run("UPDATE cabinets SET %s=? WHERE id=?" % k, (v, cid))
        return cid

    def enroll(self, cid):
        """Full enrolment through the API; returns the device key."""
        tok = self.api("POST", "/api/cabinets/%d/enrollment" % cid, {})["token"]
        code, _, body = self.app.handle("POST", "/api/v1/device/enroll", {}, json.dumps({"token": tok, "fw_version": "4.10.0"}).encode(),
                                        "2.2.2.2", T0)
        self.assertEqual(code, 200, body)
        return json.loads(body)["device_key"]

    def device_post(self, key, path, data, now=T0, raw=None):
        body = raw if raw is not None else json.dumps(data).encode()
        code, h, out = self.app.handle("POST", path, {"Authorization": "Bearer " + key}, body, "2.2.2.2", now)
        try:
            return code, json.loads(out)
        except ValueError:
            return code, out


def report(i, period_end, **over):
    r = {"report_id": "rep-%08d" % i, "period_start": period_end - 1800, "period_end": period_end,
         "sent_at": period_end, "status": "READY", "detail": "", "fw_version": "4.10.0", "config_version": 0,
         "ready_share": 1.0, "door": "closed",
         "climate": {"t_avg": 21.0, "t_min": 20.0, "t_max": 22.0, "h_avg": 40.0, "h_max": 45.0},
         "system": {"cpu_temp": 55.0, "cpu": 10.0, "mem": 30.0, "wifi": -60.0},
         "audio": {"listening": True, "beeps": 0, "rms": 120.0}, "expiry": {}, "events": []}
    r.update(over)
    return r
