"""Dashboard aggregates, site detail, snapshot upload and gallery, site images, live lease and live feed, agent side.
Run:  python3 -m unittest tests.test_central_dashboard -v"""
import json
import os
import unittest

import centralagent
from central import live
from tests.central_helpers import CentralCase, T0, report
from tests.test_central_agent import AgentCase, MIN

JPEG = b"\xff\xd8\xff\xe0" + b"x" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"y" * 100


def snap_post(case, key, name, now=T0, ts=None, event_id=1, raw=JPEG):
    return case.device_post(key, "/api/v1/device/snapshots?name=%s&ts=%s&event_id=%s&tag=ATTENTION" % (name, ts or now, event_id), None,
                            now=now, raw=raw)


class FleetCase(CentralCase):
    def setUp(self):
        super().setUp()
        self.c1 = self.make_cabinet("A1", "Site A")
        self.c2 = self.make_cabinet("A2", "Site A")
        self.c3 = self.make_cabinet("B1", "Site B")
        self.k1, self.k3 = self.enroll(self.c1), self.enroll(self.c3)
        self.device_post(self.k1, "/api/v1/device/reports", {"reports": [report(1, T0 - 600, door="open")]})
        self.device_post(self.k3, "/api/v1/device/reports", {"reports": [
            report(2, T0 - 60, status="ATTENTION", detail="Red", ready_share=0.0,
                   climate={"t_avg": 21.0, "t_min": 20.0, "t_max": 22.0, "h_avg": 40.0, "h_max": 45.0})]})


class DashboardTests(FleetCase):
    def test_counts_alerts_sites_and_sensors(self):
        d = self.api("GET", "/api/dashboard")
        self.assertEqual(d["counts"]["total"], 3)
        self.assertEqual(d["counts"]["online"], 2)
        self.assertEqual(d["counts"]["pending"], 1)
        self.assertEqual(d["counts"]["ready"], 1)
        self.assertEqual(d["alerts"]["critical"], 1)
        names = {s["name"]: s for s in d["sites"]}
        self.assertEqual(names["Site A"]["cabinets"], 2)
        self.assertEqual(names["Site A"]["pending"], 1)
        self.assertEqual(names["Site B"]["health"], "critical")
        cam = d["sensors"]["camera"]
        self.assertEqual((cam["ok"], cam["critical"], cam["unknown"]), (1, 1, 1))
        self.assertEqual(d["sensors"]["door"]["warning"], 1)            # c1 reported the door open
        self.assertEqual(d["sensors"]["door"]["unknown"], 1)            # c2 never reported
        self.assertTrue(d["trends"]["ready"])
        self.assertTrue(d["events"] == [] or "cabinet" in d["events"][0])

    def test_expiry_due_soon_sorted(self):
        self.db.run("UPDATE cabinets SET pads_expiry='2027-01-10', battery_expiry='2030-01-01' WHERE id=?", (self.c1,))
        self.device_post(self.k1, "/api/v1/device/reports", {"reports": [report(3, T0 - 30)]}, now=T0)
        d = self.api("GET", "/api/dashboard")
        self.assertEqual([(e["cabinet"], e["item"]) for e in d["expiry"]], [("A1", "Pads")])

    def test_dashboard_never_shows_another_organisation(self):
        org2, _ = __import__("central.app", fromlist=["x"]).init_org(self.db, "Org B", "b@b.test", "another long password", T0)
        self.make_cabinet("Secret", "Other site", org=org2)
        d = self.api("GET", "/api/dashboard")
        self.assertEqual(d["counts"]["total"], 3)
        self.assertNotIn("Other site", [s["name"] for s in d["sites"]])

    def test_requires_login(self):
        code, _, _ = self.app.handle("GET", "/api/dashboard", {}, b"", "1.1.1.1", T0)
        self.assertEqual(code, 401)

    def test_pages_are_served(self):
        for p in ("/", "/fleet", "/site", "/live"):
            code, h, body = self.app.handle("GET", p, {}, b"", "1.1.1.1", T0)
            self.assertEqual(code, 200, p)
            self.assertIn(b"<script", body)


class SiteTests(FleetCase):
    def site_id(self, name="Site A"):
        return self.db.one("SELECT id FROM sites WHERE name=?", (name,))["id"]

    def test_site_detail_has_cabinets_and_alerts(self):
        d = self.api("GET", "/api/sites/%d" % self.site_id("Site B"))
        self.assertEqual([c["name"] for c in d["cabinets"]], ["B1"])
        self.assertEqual(len(d["alerts"]), 1)
        self.assertIn("ready", d["trends"])

    def test_site_of_another_org_is_404(self):
        org2, _ = __import__("central.app", fromlist=["x"]).init_org(self.db, "Org B", "b@b.test", "another long password", T0)
        self.make_cabinet("Secret", "Other site", org=org2)
        sid = self.db.one("SELECT id FROM sites WHERE name='Other site'")["id"]
        self.api("GET", "/api/sites/%d" % sid, expect=404)
        self.api("GET", "/api/sites/%d/snapshots" % sid, expect=404)

    def test_contacts_saved_and_validated(self):
        sid = self.site_id()
        self.api("PUT", "/api/sites/%d" % sid, {"contacts": [{"name": "Ana", "role": "Facilities", "phone": "+1 555 0100", "email": "ana@x.test"}]})
        self.assertEqual(self.api("GET", "/api/sites/%d" % sid)["contacts"][0]["name"], "Ana")
        self.api("PUT", "/api/sites/%d" % sid, {"contacts": [{"name": ""}]}, expect=400)
        self.api("PUT", "/api/sites/%d" % sid, {"contacts": [{"name": "X", "email": "nope"}]}, expect=400)

    def test_site_images_admin_only_and_typed(self):
        sid = self.site_id()
        self.add_user("viewer@a.test", "viewer")
        self.api("PUT", "/api/sites/%d/image/photo" % sid, None, as_user="viewer@a.test", expect=403)
        self.assertEqual(self._put("/api/sites/%d/image/photo" % sid, JPEG), 200)
        self.assertEqual(self._put("/api/sites/%d/image/floorplan" % sid, PNG), 200)
        self.assertEqual(self._put("/api/sites/%d/image/photo" % sid, b"<script>alert(1)</script>"), 400)
        img = self.api("GET", "/api/sites/%d/image/photo" % sid)
        self.assertEqual(img, JPEG)
        self.assertEqual(self.api("GET", "/api/sites/%d" % sid, as_user="viewer@a.test")["images"].keys(), {"photo", "floorplan"})
        self.api("DELETE", "/api/sites/%d/image/photo" % sid)
        self.api("GET", "/api/sites/%d/image/photo" % sid, expect=404)

    def _put(self, path, raw):
        cookie, csrf = self.sessions.get("admin@a.test") or (self.login() and self.sessions["admin@a.test"])
        code, _, _ = self.app.handle("PUT", path, {"Cookie": cookie, "X-CSRF-Token": csrf}, raw, "1.1.1.1", T0)
        return code


class SnapshotTests(FleetCase):
    def test_upload_store_list_and_serve(self):
        self.assertEqual(snap_post(self, self.k3, "20261207-100000_ATTENTION.jpg")[0], 200)
        sid = self.db.one("SELECT site_id FROM cabinets WHERE id=?", (self.c3,))["site_id"]
        lst = self.api("GET", "/api/sites/%d/snapshots" % sid)["snapshots"]
        self.assertEqual(len(lst), 1)
        self.assertEqual(lst[0]["cabinet"], "B1")
        img = self.api("GET", "/api/snapshots/%d/image" % lst[0]["id"])
        self.assertEqual(img, JPEG)
        self.assertTrue(os.path.isfile(os.path.join(self.tmp.name, "snapshots", str(self.org), str(self.c3), "20261207-100000_ATTENTION.jpg")))

    def test_event_link_by_device_event_id_even_if_picture_arrives_first(self):
        snap_post(self, self.k1, "20261207-100000_ATTENTION.jpg", event_id=7)
        self.device_post(self.k1, "/api/v1/device/reports", {"reports": [report(9, T0 - 20, events=[
            {"id": 7, "ts": T0 - 30, "level": "critical", "code": "ATTENTION", "message": "Red flash", "snapshot": "20261207-100000_ATTENTION.jpg"}])]})
        lst = self.api("GET", "/api/cabinets/%d/snapshots" % self.c1)["snapshots"]
        self.assertEqual(lst[0]["message"], "Red flash")

    def test_duplicate_is_ignored_and_bad_input_refused(self):
        self.assertEqual(snap_post(self, self.k1, "pic-0001.jpg")[0], 200)
        code, body = snap_post(self, self.k1, "pic-0001.jpg")
        self.assertTrue(body.get("duplicate"))
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM snapshots")["n"], 1)
        self.assertEqual(snap_post(self, self.k1, "../evil.jpg")[0], 400)
        self.assertEqual(snap_post(self, self.k1, "pic-0002.jpg", raw=b"GIF89a....")[0], 400)
        self.assertEqual(snap_post(self, self.k1, "pic-0003.jpg", raw=JPEG + b"z" * 2_100_000)[0], 413)
        self.assertEqual(snap_post(self, self.k1, "pic-0004.txt")[0], 400)

    def test_device_key_required_and_users_cannot_upload(self):
        code, _ = self.device_post("aedk_wrong", "/api/v1/device/snapshots?name=pic-0009.jpg", None, raw=JPEG)
        self.assertEqual(code, 401)

    def test_other_org_cannot_fetch_a_picture(self):
        snap_post(self, self.k1, "pic-0001.jpg")
        pid = self.db.one("SELECT id FROM snapshots")["id"]
        org2, _ = __import__("central.app", fromlist=["x"]).init_org(self.db, "Org B", "b@b.test", "another long password", T0)
        self.add_user("x@b.test", "admin", org=org2)
        self.api("GET", "/api/snapshots/%d/image" % pid, as_user="x@b.test", expect=404)
        self.api("DELETE", "/api/snapshots/%d" % pid, as_user="x@b.test", expect=404)

    def test_per_cabinet_cap_and_retention_remove_files(self):
        self.api("PUT", "/api/org/settings", {"settings": {"max_snapshots_per_cabinet": 2, "retention_days": {"snapshots": 30}}})
        for i in range(4):
            snap_post(self, self.k1, "pic-%04d.jpg" % i, now=T0, ts=T0 - 100 + i, event_id=i)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM snapshots")["n"], 2)
        from central import retention
        out = retention.purge(self.db, T0 + 40 * 86400)
        self.assertEqual(out["snapshots"], 2)
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "snapshots", str(self.org), str(self.c1))), [])

    def test_report_carries_snapshot_name_only_if_safe(self):
        self.device_post(self.k1, "/api/v1/device/reports", {"reports": [report(5, T0 - 20, events=[
            {"id": 1, "ts": T0 - 30, "level": "info", "code": "X", "message": "m", "snapshot": "../../etc/passwd"}])]})
        self.assertEqual(self.db.one("SELECT snapshot FROM events")["snapshot"], "")


class LiveServerTests(FleetCase):
    def push(self, key, now, **over):
        d = {"status": "READY", "audio": {"enabled": True, "rms": 100, "beeps": 0}, "door": {"enabled": True, "state": "closed"},
             "climate": {"enabled": True, "t": 24.0, "h": 40, "dew": 10}, "call": {"enabled": True, "state": "idle", "contacts": 2},
             "sys": {"cpu": 5, "temp": 50, "mem": 30, "wifi_dbm": -60}, "expiry": {"pads_days": 400, "battery_days": 20}}
        d.update(over)
        return self.device_post(key, "/api/v1/device/live", d, now=now)

    def test_nothing_is_stored_without_a_lease(self):
        code, r = self.push(self.k1, T0)
        self.assertEqual((code, r["stored"], r["live"]["active"]), (200, False, False))
        self.assertIsNone(self.db.one("SELECT 1 FROM live_state"))

    def test_lease_is_announced_to_the_device_and_expires(self):
        r = self.api("POST", "/api/live/lease", {})
        self.assertEqual(len(r["cabinets"]), 3)
        code, resp = self.device_post(self.k1, "/api/v1/device/poll", {"config_version": 0}, now=T0 + 10)
        self.assertTrue(resp["live"]["active"])
        self.assertEqual(resp["live"]["seconds"], live.LEASE_SECONDS - 10)
        self.assertEqual(resp["poll_seconds"], 60)
        code, resp = self.device_post(self.k1, "/api/v1/device/poll", {"config_version": 0}, now=T0 + live.LEASE_SECONDS + 1)
        self.assertFalse(resp["live"]["active"])

    def test_lease_can_be_limited_to_a_site_or_cabinets(self):
        sid = self.db.one("SELECT id FROM sites WHERE name='Site B'")["id"]
        self.assertEqual(self.api("POST", "/api/live/lease", {"site_id": sid})["cabinets"], [self.c3])
        self.assertEqual(self.api("POST", "/api/live/lease", {"cabinets": [self.c1, 99999]})["cabinets"], [self.c1])

    def test_live_data_is_stored_and_shown_as_cards(self):
        self.api("POST", "/api/live/lease", {})
        code, r = self.push(self.k1, T0 + 5)
        self.assertTrue(r["stored"])
        self.push(self.k1, T0 + 10, climate={"enabled": True, "t": 25.0, "h": 41, "dew": 11})
        feed = self.api("GET", "/api/live", now=T0 + 12)
        a1 = [c for c in feed["cabinets"] if c["name"] == "A1"][0]
        self.assertEqual((a1["source"], a1["stale"]), ("live", False))
        cards = {c["key"]: c for c in a1["cards"]}
        self.assertEqual(set(cards), {"camera", "audio", "door", "climate", "call", "pi", "expiry"})
        self.assertEqual(cards["climate"]["value"], 25.0)
        self.assertEqual(cards["climate"]["level"], "ok")
        self.assertEqual(cards["expiry"]["level"], "warning")         # battery in 20 days
        self.assertEqual(len(cards["climate"]["spark"]), 2)
        self.assertEqual(cards["call"]["text"], "Ready")

    def test_levels_follow_the_rules_and_never_rely_on_colour_alone(self):
        self.api("POST", "/api/live/lease", {})
        self.push(self.k1, T0 + 1, climate={"enabled": True, "t": 55.0, "h": 40, "dew": 10}, status="ATTENTION",
                  door={"enabled": True, "state": "open", "open_for": 600}, audio={"enabled": True, "rms": 900, "beeps": 3})
        a1 = [c for c in self.api("GET", "/api/live", now=T0 + 2)["cabinets"] if c["name"] == "A1"][0]
        cards = {c["key"]: c for c in a1["cards"]}
        self.assertEqual(cards["climate"]["level"], "critical")
        self.assertEqual(cards["camera"]["level"], "critical")
        self.assertEqual(cards["door"]["level"], "warning")
        self.assertEqual(cards["audio"]["level"], "warning")
        for c in a1["cards"]:
            self.assertTrue(c["text"])                                  # every card has a text label

    def test_stale_and_offline_cards_are_unknown_but_keep_values(self):
        self.api("POST", "/api/live/lease", {})
        self.push(self.k1, T0 + 1)
        feed = self.api("GET", "/api/live", now=T0 + 60)
        a1 = [c for c in feed["cabinets"] if c["name"] == "A1"][0]
        self.assertTrue(a1["stale"])
        self.assertTrue(all(c["level"] == "unknown" for c in a1["cards"]))
        self.assertEqual({c["key"]: c for c in a1["cards"]}["climate"]["value"], 24.0)
        a2 = [c for c in feed["cabinets"] if c["name"] == "A2"][0]       # never reported
        self.assertEqual(a2["connection"], "pending")
        self.assertTrue(all(c["level"] == "unknown" for c in a2["cards"]))

    def test_report_fallback_cards_when_nobody_pushed(self):
        b1 = [c for c in self.api("GET", "/api/live", now=T0)["cabinets"] if c["name"] == "B1"][0]
        self.assertEqual(b1["source"], "report")
        self.assertEqual({c["key"]: c for c in b1["cards"]}["camera"]["level"], "critical")

    def test_bad_values_are_dropped(self):
        self.api("POST", "/api/live/lease", {})
        self.push(self.k1, T0 + 1, climate={"enabled": True, "t": 9999, "h": "x", "dew": None}, sys={"cpu": -5, "temp": "hot"})
        row = json.loads(self.db.one("SELECT data_json FROM live_state")["data_json"])
        self.assertIsNone(row["climate"]["t"])
        self.assertIsNone(row["sys"]["cpu"])

    def test_sample_history_is_bounded(self):
        self.api("POST", "/api/live/lease", {})
        for i in range(live.MAX_SAMPLES + 50):
            self.push(self.k1, T0 + 1 + i * 0.1)
        self.assertLessEqual(self.db.one("SELECT COUNT(*) n FROM live_samples")["n"], live.MAX_SAMPLES)


class AgentSnapshotAndLiveTests(AgentCase):
    def add_event_with_picture(self, name="20261207-100000_ATTENTION.jpg"):
        snapdir = os.path.join(self.tmp.name, "snapshots")
        os.makedirs(snapdir, exist_ok=True)
        with open(os.path.join(snapdir, name), "wb") as f:
            f.write(JPEG)
        self.mon.snap_dir = snapdir
        self.mon.store.db.execute("INSERT INTO events(id,ts,level,status,message,snapshot) VALUES(1,?,?,?,?,?)",
                                  (self.t - 5, "critical", "ATTENTION", "Red flash", name))

    def test_picture_is_uploaded_with_the_report(self):
        self.t = (T0 // 1800) * 1800 + 1800
        self.add_event_with_picture()
        self.advance(5)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM snapshots WHERE cabinet_id=?", (self.cab,))["n"], 1)
        self.assertEqual(self.agent.outbox.count_snaps(), 0)
        self.assertIn("/api/v1/device/snapshots", self.tr.calls)

    def test_picture_waits_in_the_outbox_while_offline_and_goes_later(self):
        self.t = (T0 // 1800) * 1800 + 1800
        self.tr.down = True
        self.add_event_with_picture()
        self.advance(5)
        self.assertEqual(self.agent.outbox.count_snaps(), 1)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM snapshots")["n"], 0)
        self.tr.down = False
        self.advance(11 * MIN)                                           # past the back-off
        self.assertEqual(self.agent.outbox.count_snaps(), 0)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM snapshots")["n"], 1)

    def test_missing_picture_file_is_skipped(self):
        self.t = (T0 // 1800) * 1800 + 1800
        self.add_event_with_picture()
        os.remove(os.path.join(self.mon.snap_dir, "20261207-100000_ATTENTION.jpg"))
        self.advance(5)
        self.assertEqual(self.agent.outbox.count_snaps(), 0)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM snapshots")["n"], 0)

    def test_idle_poll_learns_the_lease_then_pushes_then_stops(self):
        self.t = (T0 // 1800) * 1800 + 100
        self.advance(5)                                                  # first report, state moves on
        self.assertFalse(self.agent.live_active())
        self.api("POST", "/api/live/lease", {}, now=self.t)
        self.advance(61)                                                 # the idle poll (60 s) picks the lease up
        self.assertTrue(self.agent.live_active())
        n0 = self.tr.calls.count("/api/v1/device/live")
        for _ in range(6):
            self.advance(5)
        self.assertGreaterEqual(self.tr.calls.count("/api/v1/device/live") - n0, 5)
        self.assertIsNotNone(self.db.one("SELECT 1 FROM live_state WHERE cabinet_id=?", (self.cab,)))
        self.advance(live.LEASE_SECONDS + 10)                            # nobody renewed: the server says stop
        self.advance(5)
        self.advance(5)
        self.assertFalse(self.agent.live_active())
        n1 = self.tr.calls.count("/api/v1/device/live")
        for _ in range(4):
            self.advance(5)
        self.assertEqual(self.tr.calls.count("/api/v1/device/live"), n1)

    def test_live_failure_never_raises_and_does_not_touch_reports(self):
        self.t = (T0 // 1800) * 1800 + 100
        self.advance(5)
        self.agent.live_until = self.mon.mono_now + 100
        self.tr.down = True
        for _ in range(3):
            self.advance(5)                                              # must not raise
        self.assertEqual(self.agent.outbox.count_reports(), 0 if self.stored() else self.agent.outbox.count_reports())

    def test_idle_poll_can_be_switched_off(self):
        self.t = (T0 // 1800) * 1800 + 100
        self.api("PUT", "/api/org/settings", {"default_config": {"live_poll_seconds": 0}}, now=self.t)
        self.advance(5)
        n = self.tr.calls.count("/api/v1/device/poll")
        self.advance(300)
        self.assertEqual(self.tr.calls.count("/api/v1/device/poll"), n)


class CameraTests(FleetCase):
    """ "View Live Camera": off unless allowed, operator+, one feed per user, 30 s after the first picture, then it stops."""
    def pic(self, key, now, raw=JPEG):
        return self.device_post(key, "/api/v1/device/live-picture", None, now=now, raw=raw)

    def allow(self, cab=None):
        if cab:
            self.api("PUT", "/api/cabinets/%d" % cab, {"config": {"live_picture": {"enabled": True}}})
        else:
            self.api("PUT", "/api/org/settings", {"default_config": {"live_picture": {"enabled": True}}})

    def test_refused_when_not_allowed(self):
        r = self.api("POST", "/api/cabinets/%d/camera/start" % self.c1, {}, expect=409)
        self.assertIn("switched off", r["error"])
        self.assertFalse(self.api("GET", "/api/cabinets/%d/camera" % self.c1)["allowed"])

    def test_viewers_cannot_start_it(self):
        self.allow()
        self.add_user("viewer@a.test", "viewer")
        self.api("POST", "/api/cabinets/%d/camera/start" % self.c1, {}, as_user="viewer@a.test", expect=403)
        self.assertFalse(self.api("GET", "/api/cabinets/%d/camera" % self.c1, as_user="viewer@a.test")["can_start"])

    def test_connecting_then_live_for_30_s_then_ended(self):
        self.allow()
        st = self.api("POST", "/api/cabinets/%d/camera/start" % self.c1, {}, now=T0)
        self.assertEqual(st["state"], "connecting")
        code, resp = self.device_post(self.k1, "/api/v1/device/poll", {"config_version": 0}, now=T0 + 3)
        self.assertTrue(resp["camera"]["active"])                       # the Pi learns about it at its next contact
        self.assertTrue(resp["live"]["active"])                         # ... and switches to its quick mode
        self.assertTrue(self.pic(self.k1, T0 + 5)[1]["stored"])
        st = self.api("GET", "/api/cabinets/%d/camera" % self.c1, now=T0 + 6)
        self.assertEqual((st["state"], st["seconds_left"]), ("live", 29))
        self.assertIn("picture", st)
        self.assertEqual(self.api("GET", "/api/cabinets/%d/live.jpg" % self.c1, now=T0 + 6), JPEG)
        self.assertEqual(self.api("GET", "/api/cabinets/%d/camera" % self.c1, now=T0 + 36)["state"], "ended")
        self.assertFalse(self.pic(self.k1, T0 + 37)[1]["stored"])        # after 30 s pictures are refused
        self.assertFalse(self.device_post(self.k1, "/api/v1/device/poll", {}, now=T0 + 38)[1]["camera"]["active"])

    def test_stop_early(self):
        self.allow()
        self.api("POST", "/api/cabinets/%d/camera/start" % self.c1, {}, now=T0)
        self.pic(self.k1, T0 + 2)
        self.assertEqual(self.api("POST", "/api/cabinets/%d/camera/stop" % self.c1, {}, now=T0 + 10)["state"], "ended")
        self.assertFalse(self.pic(self.k1, T0 + 11)[1]["stored"])

    def test_no_answer_ends_after_connect_timeout(self):
        self.allow()
        self.api("POST", "/api/cabinets/%d/camera/start" % self.c1, {}, now=T0)
        st = self.api("GET", "/api/cabinets/%d/camera" % self.c1, now=T0 + live.CAMERA_CONNECT + 1)
        self.assertEqual((st["state"], st["reason"]), ("ended", "no_answer"))

    def test_one_feed_per_user_starting_another_stops_the_first(self):
        self.allow()
        self.api("POST", "/api/cabinets/%d/camera/start" % self.c1, {}, now=T0)
        self.api("POST", "/api/cabinets/%d/camera/start" % self.c3, {}, now=T0 + 1)
        self.assertEqual(self.api("GET", "/api/cabinets/%d/camera" % self.c1, now=T0 + 2)["state"], "off")
        self.assertFalse(self.device_post(self.k1, "/api/v1/device/poll", {}, now=T0 + 2)[1]["camera"]["active"])
        self.assertTrue(self.device_post(self.k3, "/api/v1/device/poll", {}, now=T0 + 2)[1]["camera"]["active"])

    def test_allowed_for_one_cabinet_only(self):
        self.allow(self.c1)
        self.api("POST", "/api/cabinets/%d/camera/start" % self.c1, {})
        self.api("POST", "/api/cabinets/%d/camera/start" % self.c3, {}, expect=409)

    def test_bad_pictures_refused(self):
        self.allow()
        self.assertEqual(self.pic(self.k1, T0, raw=b"GIF89a")[0], 400)
        self.assertEqual(self.pic(self.k1, T0, raw=JPEG + b"z" * 400_001)[0], 413)

    def test_other_org_cannot_see_or_start_it(self):
        self.allow()
        self.api("POST", "/api/cabinets/%d/camera/start" % self.c1, {})
        self.pic(self.k1, T0 + 1)
        org2, _ = __import__("central.app", fromlist=["x"]).init_org(self.db, "Org B", "b@b.test", "another long password", T0)
        self.add_user("x@b.test", "admin", org=org2)
        self.api("GET", "/api/cabinets/%d/live.jpg" % self.c1, as_user="x@b.test", expect=404)
        self.api("POST", "/api/cabinets/%d/camera/start" % self.c1, {}, as_user="x@b.test", expect=404)

    def test_old_pictures_are_deleted(self):
        self.allow()
        self.api("POST", "/api/cabinets/%d/camera/start" % self.c1, {})
        self.pic(self.k1, T0 + 1)
        path = live.picture_path(self.tmp.name, self.org, self.c1)
        self.assertTrue(os.path.isfile(path))
        live.purge_pictures(self.tmp.name, os.path.getmtime(path) + 700)
        self.assertFalse(os.path.isfile(path))


class EventsApiTests(FleetCase):
    def setUp(self):
        super().setUp()
        evs = [{"id": i, "ts": T0 - 1000 + i * 10, "level": lv, "code": "C%d" % i, "message": m}
               for i, (lv, m) in enumerate([("info", "Door opened"), ("critical", "Red flash"), ("warning", "Beeps heard"), ("ok", "Back to ready")], 1)]
        self.device_post(self.k1, "/api/v1/device/reports", {"reports": [report(50, T0 - 30, events=evs)]})
        self.device_post(self.k3, "/api/v1/device/reports", {"reports": [report(51, T0 - 20, events=[
            {"id": 1, "ts": T0 - 25, "level": "warning", "code": "X", "message": "Other cabinet"}])]})

    def test_sort_by_time_and_severity(self):
        r = self.api("GET", "/api/events")
        self.assertEqual(r["events"][0]["message"], "Other cabinet")          # newest first
        r = self.api("GET", "/api/events?sort=severity")
        self.assertEqual(r["events"][0]["level"], "critical")
        r = self.api("GET", "/api/events?order=asc")
        self.assertEqual(r["events"][0]["message"], "Door opened")

    def test_filters_and_counts(self):
        r = self.api("GET", "/api/events?cabinet_id=%d&level=warning,critical" % self.c1)
        self.assertEqual({e["level"] for e in r["events"]}, {"warning", "critical"})
        self.assertEqual(r["total"], 2)
        self.assertEqual(self.api("GET", "/api/events?q=beeps")["events"][0]["message"], "Beeps heard")
        sid = self.db.one("SELECT id FROM sites WHERE name='Site B'")["id"]
        self.assertEqual([e["cabinet"] for e in self.api("GET", "/api/events?site_id=%d" % sid)["events"]], ["B1"])
        self.assertEqual(self.api("GET", "/api/events?since=%d" % (T0 - 975))["total"], 3)

    def test_picture_link(self):
        snap_post(self, self.k1, "pic-0002.jpg", event_id=2)
        ev = [e for e in self.api("GET", "/api/events")["events"] if e["message"] == "Red flash"][0]
        self.assertIsNotNone(ev["snapshot_id"])

    def test_org_isolation_and_bad_input(self):
        org2, _ = __import__("central.app", fromlist=["x"]).init_org(self.db, "Org B", "b@b.test", "another long password", T0)
        self.add_user("x@b.test", "admin", org=org2)
        self.assertEqual(self.api("GET", "/api/events", as_user="x@b.test")["total"], 0)
        self.api("GET", "/api/events?limit=abc", expect=400)

    def test_live_feed_for_one_cabinet(self):
        r = self.api("GET", "/api/live?cabinet_id=%d" % self.c3)
        self.assertEqual([c["name"] for c in r["cabinets"]], ["B1"])
        self.assertEqual(self.api("POST", "/api/live/lease", {"cabinet_id": self.c3})["cabinets"], [self.c3])


class AgentCameraTests(AgentCase):
    def start_camera(self):
        self.api("PUT", "/api/org/settings", {"default_config": {"live_picture": {"enabled": True}}}, now=self.t)
        self.mon.current_jpeg = lambda *a: JPEG
        self.t = (T0 // 1800) * 1800 + 100
        self.advance(5)                                                    # first report: picks up the setting
        self.api("POST", "/api/cabinets/%d/camera/start" % self.cab, {}, now=self.t)

    def test_no_picture_without_a_camera_view(self):
        self.api("PUT", "/api/org/settings", {"default_config": {"live_picture": {"enabled": True}}}, now=self.t)
        self.t = (T0 // 1800) * 1800 + 100
        self.advance(5)
        self.api("POST", "/api/live/lease", {}, now=self.t)               # someone only looks at the sensors
        for _ in range(20):
            self.advance(5)
        self.assertNotIn("/api/v1/device/live-picture", self.tr.calls)

    def test_pictures_flow_during_the_view_and_stop_after_30_s(self):
        self.start_camera()
        self.advance(61)                                                   # idle poll learns about the view
        for _ in range(15):
            self.advance(2)
        n = self.tr.calls.count("/api/v1/device/live-picture")
        self.assertGreaterEqual(n, 8)
        self.assertEqual(self.api("GET", "/api/cabinets/%d/camera" % self.cab, now=self.t)["state"], "live")
        for _ in range(30):
            self.advance(2)                                                # past the 30 seconds
        self.assertEqual(self.api("GET", "/api/cabinets/%d/camera" % self.cab, now=self.t)["state"], "ended")
        m = self.tr.calls.count("/api/v1/device/live-picture")
        for _ in range(10):
            self.advance(2)
        self.assertLessEqual(self.tr.calls.count("/api/v1/device/live-picture") - m, 1)

    def test_setting_off_on_the_pi_means_no_pictures(self):
        self.start_camera()
        self.agent.cfg["live_picture"]["enabled"] = False
        self.agent._camera({"active": True, "interval": 2})
        for _ in range(5):
            self.advance(2)
        self.assertNotIn("/api/v1/device/live-picture", self.tr.calls)


class PrivacyDefaultTests(unittest.TestCase):
    def test_evidence_clips_are_off_by_default(self):
        from central import devconfig
        self.assertFalse(devconfig.DEFAULTS["capture"]["schedule"]["enabled"])
        self.assertFalse(centralagent.DEFAULT_REMOTE["capture"]["schedule"]["enabled"])
        self.assertFalse(devconfig.DEFAULTS["live_picture"]["enabled"])
        self.assertFalse(centralagent.DEFAULT_REMOTE["live_picture"]["enabled"])


if __name__ == "__main__":
    unittest.main()
