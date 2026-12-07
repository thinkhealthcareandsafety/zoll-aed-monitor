"""Data ingestion: python3 -m unittest tests.test_central_ingest -v"""
import json
import unittest

from tests.central_helpers import CentralCase, T0, report


class IngestTests(CentralCase):
    def setUp(self):
        super().setUp()
        self.cab1, self.cab2 = self.make_cabinet("Cab 1"), self.make_cabinet("Cab 2")
        self.k1, self.k2 = self.enroll(self.cab1), self.enroll(self.cab2)

    def test_report_is_stored_against_the_cabinet_of_the_key(self):
        code, r = self.device_post(self.k1, "/api/v1/device/reports", report(1, T0, climate={
            "t_avg": 30.0, "t_min": 29.0, "t_max": 31.0, "h_avg": 50.0, "h_max": 55.0}))
        self.assertEqual(code, 200)
        self.assertEqual(r["results"][0]["status"], "stored")
        row = self.db.one("SELECT cabinet_id, temp_avg FROM readings")
        self.assertEqual((row["cabinet_id"], row["temp_avg"]), (self.cab1, 30.0))
        self.assertIsNone(self.db.one("SELECT 1 FROM readings WHERE cabinet_id=?", (self.cab2,)))

    def test_payload_cannot_choose_another_cabinet(self):
        self.device_post(self.k1, "/api/v1/device/reports", report(2, T0, cabinet_id=self.cab2))
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM readings WHERE cabinet_id=?", (self.cab2,))["n"], 0)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM readings WHERE cabinet_id=?", (self.cab1,))["n"], 1)

    def test_duplicate_report_is_idempotent(self):
        self.device_post(self.k1, "/api/v1/device/reports", report(3, T0))
        _, r = self.device_post(self.k1, "/api/v1/device/reports", report(3, T0))
        self.assertEqual(r["results"][0]["status"], "duplicate")
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM readings")["n"], 1)

    def test_same_report_id_from_two_cabinets_is_not_a_duplicate(self):
        self.device_post(self.k1, "/api/v1/device/reports", report(4, T0))
        _, r = self.device_post(self.k2, "/api/v1/device/reports", report(4, T0))
        self.assertEqual(r["results"][0]["status"], "stored")

    def test_buffered_backlog_after_outage_keeps_order_and_current_state(self):
        backlog = [report(10 + i, T0 - 3600 + i * 1800, status="READY" if i else "ATTENTION") for i in range(3)]
        # newest report sent first, to prove ingestion sorts oldest-first
        code, r = self.device_post(self.k1, "/api/v1/device/reports", {"reports": list(reversed(backlog))}, now=T0 + 60)
        self.assertEqual(code, 200)
        self.assertEqual([x["status"] for x in r["results"]], ["stored"] * 3)
        rows = self.db.q("SELECT ts FROM readings WHERE cabinet_id=? ORDER BY ts", (self.cab1,))
        self.assertEqual(len(rows), 3)
        st = self.db.one("SELECT status, last_period_end FROM cabinet_state WHERE cabinet_id=?", (self.cab1,))
        self.assertEqual((st["status"], st["last_period_end"]), ("READY", T0 - 3600 + 2 * 1800))
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM reports WHERE buffered=1")["n"], 2)   # the two reports older than 15 min

    def test_old_report_arriving_late_does_not_overwrite_newer_state(self):
        self.device_post(self.k1, "/api/v1/device/reports", report(20, T0, status="READY"))
        self.device_post(self.k1, "/api/v1/device/reports", report(21, T0 - 7200, status="ATTENTION"), now=T0 + 5)
        self.assertEqual(self.db.one("SELECT status FROM cabinet_state WHERE cabinet_id=?", (self.cab1,))["status"], "READY")
        self.assertIsNone(self.db.one("SELECT 1 FROM alerts WHERE rule='aed_status'"))   # old problem: history only
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM readings")["n"], 2)

    def test_events_are_deduplicated_and_commands_acknowledged(self):
        cmd = self.api("POST", "/api/commands", {"type": "take_snapshot", "targets": {"cabinets": [self.cab1]}})
        ev = {"id": 7, "ts": T0 - 10, "level": "warning", "code": "DOOR", "message": "Door opened"}
        _, r = self.device_post(self.k1, "/api/v1/device/reports", report(30, T0, events=[ev]))
        self.assertEqual(r["commands"][0]["type"], "take_snapshot")
        done = [{"id": r["commands"][0]["id"], "ok": True, "result": "saved"}]
        self.device_post(self.k1, "/api/v1/device/reports", report(31, T0 + 1800, events=[ev], command_results=done), now=T0 + 1800)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM events")["n"], 1)
        self.assertEqual(self.db.one("SELECT state FROM commands")["state"], "done")

    def test_bad_reports_are_rejected_not_stored(self):
        bad = [report(40, T0, ready_share=7), report(41, T0 + 10 ** 6), report(42, T0, climate={"t_avg": "hot"})]
        bad[0]["report_id"] = "x"                                  # malformed id as well
        code, r = self.device_post(self.k1, "/api/v1/device/reports", {"reports": bad})
        self.assertEqual(code, 200)
        self.assertEqual([x["status"] for x in r["results"]], ["rejected"] * 3)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM readings")["n"], 0)

    def test_too_many_reports_in_one_batch(self):
        code, _ = self.device_post(self.k1, "/api/v1/device/reports", {"reports": [report(i, T0) for i in range(51)]})
        self.assertEqual(code, 400)

    def test_authentication(self):
        self.assertEqual(self.device_post("aedk_wrong", "/api/v1/device/reports", report(50, T0))[0], 401)
        self.assertEqual(self.device_post("", "/api/v1/device/reports", report(50, T0))[0], 401)
        self.api("POST", "/api/cabinets/%d/revoke-device" % self.cab1, {})
        self.assertEqual(self.device_post(self.k1, "/api/v1/device/reports", report(51, T0))[0], 401)

    def test_https_is_required_unless_dev_mode(self):
        self.app.cfg["allow_insecure"] = False
        code, _, _ = self.app.handle("POST", "/api/v1/device/reports", {"Authorization": "Bearer " + self.k1}, b"{}", "x", T0)
        self.assertEqual(code, 400)
        code, _, body = self.app.handle("POST", "/api/v1/device/reports", {
            "Authorization": "Bearer " + self.k1, "X-Forwarded-Proto": "https"}, json.dumps(report(80, T0)).encode(), "x", T0)
        self.assertEqual(code, 200, body)    # behind an HTTPS proxy it is accepted

    def test_enrollment_code_is_single_use_and_replaces_old_key(self):
        tok = self.api("POST", "/api/cabinets/%d/enrollment" % self.cab1, {})["token"]
        c1, _, b1 = self.app.handle("POST", "/api/v1/device/enroll", {}, json.dumps({"token": tok}).encode(), "3.3.3.3", T0)
        c2, _, _ = self.app.handle("POST", "/api/v1/device/enroll", {}, json.dumps({"token": tok}).encode(), "3.3.3.3", T0)
        self.assertEqual((c1, c2), (200, 403))
        self.assertEqual(self.device_post(self.k1, "/api/v1/device/reports", report(60, T0))[0], 401)   # old key revoked
        self.assertEqual(self.device_post(json.loads(b1)["device_key"], "/api/v1/device/reports", report(60, T0))[0], 200)

    def test_config_is_sent_only_when_the_device_has_an_old_version(self):
        _, r = self.device_post(self.k1, "/api/v1/device/reports", report(70, T0, config_version=0))
        self.assertIn("config", r)
        _, r = self.device_post(self.k1, "/api/v1/device/reports", report(71, T0 + 1, config_version=r["config_version"]))
        self.assertNotIn("config", r)

    def test_clip_upload(self):
        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("0001.jpg", b"jpeg")
        path = "/api/v1/device/clips?clip_id=clip-00000001&reason=beep&started_at=%d&duration=30&frames=1" % T0
        self.assertEqual(self.device_post(self.k1, path, None, raw=buf.getvalue())[0], 200)
        self.assertTrue(self.device_post(self.k1, path, None, raw=buf.getvalue())[1]["duplicate"])
        self.assertEqual(self.device_post(self.k1, path.replace("00000001", "00000002"), None, raw=b"not a zip")[0], 400)
        clips = self.api("GET", "/api/cabinets/%d/clips" % self.cab1)["clips"]
        self.assertEqual(len(clips), 1)
        self.assertEqual(self.api("GET", "/api/clips/%d/download" % clips[0]["id"])[:2], b"PK")


if __name__ == "__main__":
    unittest.main()
