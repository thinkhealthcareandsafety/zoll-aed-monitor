"""Maintenance log, false-alarm flag, central call list (refuses emergency numbers), CSV, platform health.
Run:  python3 -m unittest tests.test_central_phase2 -v"""
import csv
import io

from central.app import Scheduler
from tests.central_helpers import CentralCase, T0, report


class Phase2Tests(CentralCase):
    def setUp(self):
        super().setUp()
        self.c1 = self.make_cabinet("A1", "Site A")
        self.key = self.enroll(self.c1)
        self.device_post(self.key, "/api/v1/device/reports", {"reports": [report(1, T0 - 60, status="ATTENTION")]})
        self.add_user("viewer@a.test", "viewer")
        self.add_user("op@a.test", "operator")

    def test_maintenance_log_roles_and_tasks(self):
        self.api("POST", "/api/cabinets/%d/maintenance" % self.c1, {"kind": "note", "note": "x"}, as_user="viewer@a.test", expect=403)
        self.api("POST", "/api/cabinets/%d/maintenance" % self.c1, {"kind": "task", "note": "Replace pads"}, as_user="op@a.test", expect=400)
        tid = self.api("POST", "/api/cabinets/%d/maintenance" % self.c1, {"kind": "task", "note": "Replace pads", "due_date": "2027-01-05"}, as_user="op@a.test")["id"]
        self.api("POST", "/api/cabinets/%d/maintenance" % self.c1, {"kind": "visit", "note": "Checked"}, as_user="op@a.test")
        self.api("POST", "/api/cabinets/%d/maintenance" % self.c1, {"kind": "bogus"}, expect=400)
        self.assertEqual(len(self.api("GET", "/api/cabinets/%d/maintenance" % self.c1, as_user="viewer@a.test")["entries"]), 2)
        self.assertEqual(len(self.api("GET", "/api/maintenance/open")["tasks"]), 1)
        self.api("POST", "/api/maintenance/%d/done" % tid, {}, as_user="op@a.test")
        self.assertEqual(self.api("GET", "/api/maintenance/open")["tasks"], [])

    def test_false_alarm_flag_and_weekly_rate(self):
        a = self.api("GET", "/api/alerts")["alerts"][0]
        self.api("POST", "/api/alerts/%d/false-alarm" % a["id"], {"value": True}, as_user="op@a.test")
        rate = self.api("GET", "/api/alerts/false-alarm-rate")["cabinets"][0]
        self.assertEqual((rate["alerts"], rate["false_alarms"], rate["rate"]), (1, 1, 1.0))
        self.api("POST", "/api/alerts/%d/false-alarm" % a["id"], {}, as_user="viewer@a.test", expect=403)

    def test_call_list_refuses_emergency_numbers(self):
        bad = self.api("PUT", "/api/call-contacts", {"site_id": None, "contacts": [{"name": "Police", "target": "100"}]}, expect=400)
        self.assertIn("refused", bad["error"])
        for t in ("112", "911", "sip:999@x.test", "0112"):
            self.api("PUT", "/api/call-contacts", {"contacts": [{"name": "X", "target": t}]}, expect=400)
        self.api("PUT", "/api/call-contacts", {"contacts": [{"name": "Desk", "target": "+91 98765 43210"}, {"name": "Lead", "target": "sip:lead@pbx.test"}]})
        got = self.api("GET", "/api/call-contacts")["contacts"]
        self.assertEqual([c["name"] for c in got], ["Desk", "Lead"])
        self.api("PUT", "/api/call-contacts", {"contacts": []}, as_user="op@a.test", expect=403)

    def test_csv_is_scoped_and_safe(self):
        self.db.run("UPDATE cabinets SET name='=HYPERLINK(\"x\")' WHERE id=?", (self.c1,))
        out = self.api("GET", "/api/reports/readings.csv?cabinet_id=%d&hours=24" % self.c1, as_user="viewer@a.test")
        rows = list(csv.reader(io.StringIO(out.decode())))
        self.assertEqual(rows[0][0], "site")
        self.assertTrue(rows[1][1].startswith("'="))
        org2, _ = __import__("central.app", fromlist=["x"]).init_org(self.db, "Org B", "b@b.test", "another long password", T0)
        cid = self.make_cabinet("S", "Other", org=org2)
        self.api("GET", "/api/reports/readings.csv?cabinet_id=%d" % cid, expect=404)

    def test_platform_health_admin_only(self):
        self.api("GET", "/api/platform/health", as_user="op@a.test", expect=403)
        Scheduler(self.db, {}).tick(T0)
        h = self.api("GET", "/api/platform/health")
        self.assertTrue(h["scheduler_ok"])
        self.assertEqual((h["cabinets"], h["devices"], h["schema_version"]), (1, 1, 2))
