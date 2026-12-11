"""Auth, roles, organisation isolation, configuration, audit log, retention: python3 -m unittest tests.test_central_api -v"""
import json
import os
import unittest

from central import devconfig, retention
from tests.central_helpers import CentralCase, PW, T0, report

DAY = 86400


class ApiTests(CentralCase):
    def test_login_lockout_and_logout(self):
        for _ in range(8):
            code, _, _ = self.app.handle("POST", "/api/login", {}, json.dumps({"email": "admin@a.test", "password": "nope"}).encode(), "9.9.9.9", T0)
            self.assertEqual(code, 401)
        code, _, body = self.app.handle("POST", "/api/login", {}, json.dumps({"email": "admin@a.test", "password": PW}).encode(), "9.9.9.9", T0)
        self.assertEqual(code, 401)                                   # locked even with the right password
        code, _, _ = self.app.handle("POST", "/api/login", {}, json.dumps({"email": "admin@a.test", "password": PW}).encode(), "9.9.9.9", T0 + 400)
        self.assertEqual(code, 200)
        self.api("POST", "/api/logout", {}, now=T0 + 400)
        cookie, _ = self.sessions["admin@a.test"]
        self.assertEqual(self.app.handle("GET", "/api/me", {"Cookie": cookie}, b"", "x", T0 + 401)[0], 401)   # session is gone

    def test_requires_session_and_csrf(self):
        self.assertEqual(self.app.handle("GET", "/api/fleet", {}, b"", "x", T0)[0], 401)
        self.login()
        cookie, _ = self.sessions["admin@a.test"]
        code, _, _ = self.app.handle("POST", "/api/sites", {"Cookie": cookie}, b'{"name":"X"}', "x", T0)
        self.assertEqual(code, 403)                                   # no CSRF header
        code, _, _ = self.app.handle("GET", "/api/fleet", {"Cookie": cookie}, b"", "x", T0 + 13 * 3600)
        self.assertEqual(code, 401)                                   # session expired

    def test_roles(self):
        for e, r in (("v@a.test", "viewer"), ("o@a.test", "operator")):
            self.add_user(e, r)
        site = self.api("POST", "/api/sites", {"name": "HQ"})["id"]
        cab = self.api("POST", "/api/cabinets", {"name": "Lobby", "site_id": site})["id"]
        self.api("GET", "/api/fleet", as_user="v@a.test")
        self.api("POST", "/api/sites", {"name": "Z"}, as_user="o@a.test", expect=403)
        self.api("PUT", "/api/cabinets/%d" % cab, {"name": "x"}, as_user="o@a.test", expect=403)
        self.api("GET", "/api/audit", as_user="o@a.test", expect=403)
        self.api("GET", "/api/users", as_user="v@a.test", expect=403)
        cmd = {"type": "take_snapshot", "targets": {"cabinets": [cab]}}
        self.api("POST", "/api/commands", cmd, as_user="v@a.test", expect=403)
        self.api("POST", "/api/commands", cmd, as_user="o@a.test")
        self.api("POST", "/api/commands", {"type": "restart_monitor", "targets": {"cabinets": [cab]}}, as_user="o@a.test", expect=403)
        self.api("POST", "/api/commands", {"type": "restart_monitor", "targets": {"cabinets": [cab]}})

    def test_organisations_are_isolated(self):
        from central.app import init_org
        org_b, _ = init_org(self.db, "Org B", "admin@b.test", PW, T0)
        cab_b = self.make_cabinet("B-cab", "B-site", org=org_b)
        cab_a = self.make_cabinet("A-cab")
        names = [c["name"] for c in self.api("GET", "/api/fleet")["cabinets"]]
        self.assertEqual(names, ["A-cab"])
        self.api("GET", "/api/cabinets/%d" % cab_b, expect=404)
        self.api("PUT", "/api/cabinets/%d" % cab_b, {"name": "hijack"}, expect=404)
        self.api("POST", "/api/cabinets/%d/enrollment" % cab_b, {}, expect=404)
        self.api("POST", "/api/commands", {"type": "sync_now", "targets": {"cabinets": [cab_b]}}, expect=400)
        self.api("POST", "/api/groups", {"name": "g", "cabinets": [cab_b]}, expect=400)
        self.assertEqual(self.api("GET", "/api/cabinets/%d" % cab_a)["cabinet"]["name"], "A-cab")

    def test_fleet_overview_shows_every_cabinet_with_its_status(self):
        cabs = [self.make_cabinet("C%d" % i) for i in range(3)]
        keys = [self.enroll(c) for c in cabs]
        self.device_post(keys[0], "/api/v1/device/reports", report(1, T0 - 600), now=T0)
        self.device_post(keys[1], "/api/v1/device/reports", report(1, T0 - 100 * 60, status="ATTENTION"), now=T0 - 100 * 60)
        f = self.api("GET", "/api/fleet", now=T0)
        by = {c["name"]: c for c in f["cabinets"]}
        self.assertEqual((by["C0"]["connection"], by["C0"]["health"]), ("online", "ok"))
        self.assertEqual((by["C1"]["connection"], by["C1"]["health"]), ("offline", "critical"))
        self.assertEqual((by["C2"]["connection"], by["C2"]["health"]), ("pending", "unknown"))
        self.assertEqual(f["counts"]["online"], 1)

    def test_cabinet_history_is_per_cabinet(self):
        a, b = self.make_cabinet("A"), self.make_cabinet("B")
        ka, kb = self.enroll(a), self.enroll(b)
        for i in range(5):
            self.device_post(ka, "/api/v1/device/reports", report(i, T0 - i * 1800), now=T0)
        self.device_post(kb, "/api/v1/device/reports", report(1, T0), now=T0)
        ra = self.api("GET", "/api/cabinets/%d/readings?hours=24" % a)
        self.assertEqual(len(ra["rows"]), 5)
        self.assertEqual(len(self.api("GET", "/api/cabinets/%d/readings?hours=24" % b)["rows"]), 1)
        self.assertEqual(self.api("GET", "/api/cabinets/%d/readings?hours=720" % a, now=T0)["bucket"], "hour")

    def test_configuration_validation_versioning_and_audit(self):
        cab = self.make_cabinet()
        v0 = self.api("GET", "/api/cabinets/%d" % cab)["cabinet"]["config_version"]
        self.api("PUT", "/api/cabinets/%d" % cab, {"config": {"capture": {"schedule": {"duration_seconds": 5000}}}}, expect=400)
        self.api("PUT", "/api/cabinets/%d" % cab, {"config": {"nonsense": 1}}, expect=400)
        self.api("PUT", "/api/cabinets/%d" % cab, {"config": {"capture": {"schedule": {"duration_seconds": 90},
                                                                           "triggers": {"beep": {"min_beeps": 3}}}}})
        d = self.api("GET", "/api/cabinets/%d" % cab)
        self.assertEqual(d["cabinet"]["config_version"], v0 + 1)
        eff = d["config_effective"]["capture"]
        self.assertEqual((eff["schedule"]["duration_seconds"], eff["schedule"]["interval_minutes"],
                          eff["triggers"]["beep"]["min_beeps"]), (90, 30, 3))      # override merged over defaults
        # organisation default flows down, site and cabinet override it
        self.api("PUT", "/api/org/settings", {"default_config": {"report_minutes": 20}})
        self.assertEqual(self.api("GET", "/api/cabinets/%d" % cab)["config_effective"]["report_minutes"], 20)
        entries = self.api("GET", "/api/audit")["entries"]
        actions = [e["action"] for e in entries]
        self.assertIn("cabinet.update", actions)
        self.assertIn("org.settings", actions)
        upd = [e for e in entries if e["action"] == "cabinet.update"][0]
        self.assertEqual(upd["actor"], "admin@a.test")
        self.assertIn("config_json", upd["after"])

    def test_audit_log_records_before_and_after_and_never_secrets(self):
        site = self.api("POST", "/api/sites", {"name": "HQ"})["id"]
        self.api("PUT", "/api/sites/%d" % site, {"name": "HQ2", "address": "1 Road"})
        self.api("POST", "/api/users", {"email": "new@a.test", "role": "viewer", "password": "a-long-password-1"})
        e = {x["action"]: x for x in self.api("GET", "/api/audit")["entries"]}
        self.assertEqual((e["site.update"]["before"]["name"], e["site.update"]["after"]["name"]), ("HQ", "HQ2"))
        self.assertNotIn("a-long-password-1", json.dumps(e))
        self.assertNotIn("password_hash", json.dumps(e))

    def test_group_command_reaches_every_member_and_nobody_else(self):
        cabs = [self.make_cabinet("C%d" % i) for i in range(3)]
        g = self.api("POST", "/api/groups", {"name": "Floor 1", "cabinets": cabs[:2]})["id"]
        r = self.api("POST", "/api/commands", {"type": "record_clip", "args": {"seconds": 20}, "targets": {"group_id": g}})
        self.assertEqual(sorted(r["cabinets"]), sorted(cabs[:2]))
        keys = [self.enroll(c) for c in cabs]
        _, resp = self.device_post(keys[0], "/api/v1/device/poll", {"config_version": 0}, now=T0 + 5)
        self.assertEqual(resp["commands"][0]["args"], {"seconds": 20})
        _, resp = self.device_post(keys[2], "/api/v1/device/poll", {"config_version": 0}, now=T0 + 5)
        self.assertEqual(resp["commands"], [])
        self.api("POST", "/api/commands", {"type": "record_clip", "args": {"seconds": 9999}, "targets": {"group_id": g}}, expect=400)

    def test_commands_expire(self):
        cab = self.make_cabinet()
        key = self.enroll(cab)
        self.api("POST", "/api/commands", {"type": "sync_now", "targets": {"cabinets": [cab]}})
        _, resp = self.device_post(key, "/api/v1/device/poll", {}, now=T0 + 2 * DAY)
        self.assertEqual(resp["commands"], [])
        self.assertEqual(self.db.one("SELECT state FROM commands")["state"], "expired")

    def test_retention_deletes_old_data_per_organisation_settings(self):
        cab = self.make_cabinet()
        key = self.enroll(cab)
        self.api("POST", "/api/cabinets/%d/enrollment" % cab, {})
        for i, age in enumerate((400, 100, 1)):
            t = T0 - age * DAY
            self.device_post(key, "/api/v1/device/reports", report(i, t, events=[{"id": i + 1, "ts": t, "level": "info",
                                                                                    "code": "X", "message": "m"}]), now=t + 1)
        clip = os.path.join(self.tmp.name, "clip.zip")
        with open(clip, "wb") as f:
            f.write(b"PK\x03\x04")
        self.db.run("INSERT INTO clips(org_id,cabinet_id,clip_id,reason,started_at,size,path,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (self.org, cab, "old-clip-1", "beep", T0 - 40 * DAY, 4, clip, T0))
        s = self.api("GET", "/api/org/settings", now=T0)["settings"]
        s["retention_days"].update({"readings": 365, "events": 90, "clips": 30})
        self.api("PUT", "/api/org/settings", {"settings": s}, now=T0)
        counts = retention.purge(self.db, T0)
        self.assertEqual((counts["readings"], counts["events"], counts["clips"]), (1, 2, 1))
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM readings")["n"], 2)
        self.assertFalse(os.path.exists(clip))
        self.assertGreaterEqual(self.db.one("SELECT COUNT(*) n FROM audit_log")["n"], 1)     # audit kept (retention 0 = forever)
        self.api("PUT", "/api/org/settings", {"settings": {"retention_days": {"readings": 99999}}}, expect=400)

    def test_user_management(self):
        self.api("POST", "/api/users", {"email": "x@a.test", "role": "viewer", "password": "short"}, expect=400)
        uid = self.api("POST", "/api/users", {"email": "x@a.test", "role": "viewer", "password": "a-long-password-1"})["id"]
        self.api("POST", "/api/users", {"email": "X@a.test", "role": "viewer", "password": "a-long-password-1"}, expect=409)
        self.api("PUT", "/api/users/%d" % uid, {"active": False})
        code, _, _ = self.app.handle("POST", "/api/login", {}, json.dumps({"email": "x@a.test", "password": "a-long-password-1"}).encode(), "1", T0)
        self.assertEqual(code, 401)
        me = self.db.one("SELECT id FROM users WHERE email='admin@a.test'")["id"]
        self.api("PUT", "/api/users/%d" % me, {"role": "viewer"}, expect=400)

    def test_static_pages_have_csp_and_no_path_escape(self):
        code, h, _ = self.app.handle("GET", "/login", {}, b"", "x", T0)
        self.assertEqual(code, 200)
        self.assertIn("script-src 'self'", h["Content-Security-Policy"])
        self.assertNotIn("unsafe-inline", h["Content-Security-Policy"])
        self.assertEqual(self.app.handle("GET", "/static/../api.py", {}, b"", "x", T0)[0], 404)

    def test_config_validation_unit(self):
        self.assertEqual(devconfig.validate({"report_minutes": 30}), [])
        self.assertTrue(devconfig.validate({"report_minutes": 1}))
        self.assertEqual(devconfig.validate({"urgent_push": {"enabled": False, "min_gap_seconds": 60, "door": False}}), [])
        self.assertTrue(devconfig.validate({"urgent_push": {"min_gap_seconds": 1}}))
        self.assertTrue(devconfig.validate({"capture": {"triggers": {"beep": {"enabled": "yes"}}}}))


if __name__ == "__main__":
    unittest.main()


class SiteMapPositionTest(CentralCase):
    def test_map_position_is_saved_listed_and_cleared(self):
        sid = self.api("POST", "/api/sites", {"name": "TH Office", "lat": 18.5204, "lon": 73.8567})["id"]
        site = [s for s in self.api("GET", "/api/sites")["sites"] if s["id"] == sid][0]
        self.assertEqual((site["lat"], site["lon"]), (18.5204, 73.8567))
        self.make_cabinet("Cab 1", site="TH Office")
        rolled = [s for s in self.api("GET", "/api/dashboard")["sites"] if s["id"] == sid][0]
        self.assertEqual((rolled["lat"], rolled["lon"]), (18.5204, 73.8567))
        self.api("PUT", "/api/sites/%d" % sid, {"lat": None, "lon": None})
        site = [s for s in self.api("GET", "/api/sites")["sites"] if s["id"] == sid][0]
        self.assertIsNone(site["lat"])

    def test_bad_map_positions_are_refused(self):
        sid = self.api("POST", "/api/sites", {"name": "HQ"})["id"]
        for bad in ({"lat": 91, "lon": 10}, {"lat": 10, "lon": 181}, {"lat": 10}, {"lat": "18", "lon": "73"}, {"lat": True, "lon": 1}):
            self.api("PUT", "/api/sites/%d" % sid, bad, expect=400)
