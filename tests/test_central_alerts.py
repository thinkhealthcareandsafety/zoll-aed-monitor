"""Alert triggering and the scheduled reporting interval: python3 -m unittest tests.test_central_alerts -v"""
import json
import unittest

from central import alerts, notify
from central.app import Scheduler
from tests.central_helpers import CentralCase, T0, report

MIN = 60


class AlertTests(CentralCase):
    def setUp(self):
        super().setUp()
        self.cab = self.make_cabinet()
        self.key = self.enroll(self.cab)
        self.sent = []
        self.sched = Scheduler(self.db, {}, webhook=lambda u, p: self.sent.append(p), mail=lambda *a: None)

    def send(self, i, t, **kw):
        return self.device_post(self.key, "/api/v1/device/reports", report(i, t, **kw), now=t)

    def active(self, rule=None):
        q = "SELECT * FROM alerts WHERE state!='resolved'" + (" AND rule='%s'" % rule if rule else "")
        return self.db.q(q)

    # ---------- the scheduled 30-minute interval ----------
    def test_connection_state_follows_the_interval(self):
        cs = lambda age: alerts.connection_state(T0 - age * MIN, 30, 5, T0)
        self.assertEqual(alerts.connection_state(None, 30, 5, T0), "pending")
        self.assertEqual([cs(29), cs(35)], ["online", "online"])        # up to interval + grace
        self.assertEqual([cs(36), cs(65)], ["late", "late"])             # one report missed
        self.assertEqual([cs(66), cs(500)], ["offline", "offline"])      # two missed

    def test_missed_report_warns_then_goes_critical_then_clears(self):
        self.send(1, T0)
        self.sched.tick(T0 + 30 * MIN)
        self.assertEqual(self.active("missed_report"), [])               # on time (within grace)
        self.sched.tick(T0 + 40 * MIN)
        a = self.active("missed_report")
        self.assertEqual((len(a), a[0]["severity"]), (1, "warning"))
        self.sched.tick(T0 + 70 * MIN)
        a = self.active("missed_report")
        self.assertEqual((len(a), a[0]["severity"], a[0]["title"]), (1, "critical", "Cabinet offline"))
        self.sched.tick(T0 + 71 * MIN)
        self.assertEqual(len(self.active("missed_report")), 1)            # still one alert, not one per minute
        self.send(2, T0 + 80 * MIN)
        self.assertEqual(self.active("missed_report"), [])               # report arrives: resolved by itself
        r = self.db.one("SELECT resolved_how FROM alerts WHERE rule='missed_report'")
        self.assertEqual(r["resolved_how"], "auto")

    def test_cabinet_that_never_reported_does_not_alert(self):
        other = self.make_cabinet("Never")
        self.sched.tick(T0 + 24 * 3600)
        self.assertFalse([a for a in self.active() if a["cabinet_id"] == other])

    def test_interval_follows_the_cabinet_config(self):
        self.api("PUT", "/api/cabinets/%d" % self.cab, {"config": {"report_minutes": 60}})
        self.send(3, T0)
        self.sched.tick(T0 + 40 * MIN)
        self.assertEqual(self.active("missed_report"), [])               # 60-minute cabinet is not late at 40
        self.sched.tick(T0 + 70 * MIN)
        self.assertEqual(len(self.active("missed_report")), 1)

    def test_maintenance_mode_holds_alerts_back(self):
        self.send(4, T0)
        self.db.run("UPDATE cabinets SET maintenance_until=? WHERE id=?", (T0 + 10 * 3600, self.cab))
        self.sched.tick(T0 + 90 * MIN)
        self.assertEqual(self.active(), [])
        self.sched.tick(T0 + 11 * 3600)
        self.assertEqual(len(self.active("missed_report")), 1)

    # ---------- readings outside the acceptable range ----------
    def test_reading_out_of_range_opens_and_clears(self):
        hot = {"t_avg": 48.0, "t_min": 40.0, "t_max": 52.0, "h_avg": 40.0, "h_max": 45.0}
        self.send(10, T0, climate=hot)
        a = self.active("range:temp_max:>")
        self.assertEqual((len(a), a[0]["severity"]), (1, "critical"))    # 52 > 50
        self.send(11, T0 + 30 * MIN, climate=dict(hot, t_max=47.0))
        a = self.active("range:temp_max:>")
        self.assertEqual((len(a), a[0]["severity"]), (1, "warning"))     # same alert, now only above the warning limit
        self.send(12, T0 + 60 * MIN)
        self.assertEqual(self.active("range:temp_max:>"), [])

    def test_warning_threshold_between_the_two_limits(self):
        self.send(13, T0, climate={"t_avg": 44.0, "t_min": 40.0, "t_max": 47.0, "h_avg": 40.0, "h_max": 45.0})
        self.assertEqual(self.active("range:temp_max:>")[0]["severity"], "warning")

    def test_custom_threshold_per_cabinet_replaces_the_default(self):
        rules = self.api("GET", "/api/alert-rules")["rules"]
        rules.append({"cabinet_id": self.cab, "metric": "temp_max", "op": ">", "threshold": 30, "severity": "warning"})
        self.api("PUT", "/api/alert-rules", {"rules": rules})
        self.send(14, T0, climate={"t_avg": 28.0, "t_min": 25.0, "t_max": 33.0, "h_avg": 40.0, "h_max": 45.0})
        self.assertEqual(len(self.active("range:temp_max:>")), 1)
        other = self.make_cabinet("Cab 2")
        key2 = self.enroll(other)
        self.device_post(key2, "/api/v1/device/reports", report(14, T0, climate={"t_avg": 28.0, "t_min": 25.0, "t_max": 33.0,
                                                                                "h_avg": 40.0, "h_max": 45.0}), now=T0)
        self.assertFalse([a for a in self.active() if a["cabinet_id"] == other])   # default 45 limit still applies there

    def test_aed_status_alert(self):
        self.send(20, T0, status="ATTENTION", detail="Red flash")
        a = self.active("aed_status")
        self.assertEqual((a[0]["severity"], a[0]["title"]), ("critical", "AED needs attention"))
        self.send(21, T0 + 30 * MIN, status="READY")
        self.assertEqual(self.active("aed_status"), [])

    def test_expiry_alerts_use_the_platform_dates(self):
        # T0 is 2027-01-15: pads expire in 10 days, battery already expired
        self.api("PUT", "/api/cabinets/%d" % self.cab, {"pads_expiry": "2027-01-25", "battery_expiry": "2027-01-01"})
        self.send(30, T0)
        self.assertEqual(self.active("expiry_pads")[0]["severity"], "warning")
        self.assertEqual(self.active("expiry_battery")[0]["severity"], "critical")

    # ---------- acknowledge / resolve ----------
    def test_acknowledge_and_resolve(self):
        self.send(40, T0, status="DARK")
        aid = self.active("aed_status")[0]["id"]
        self.add_user("viewer@a.test", "viewer")
        self.add_user("op@a.test", "operator")
        self.api("POST", "/api/alerts/%d/acknowledge" % aid, {}, as_user="viewer@a.test", expect=403)
        self.api("POST", "/api/alerts/%d/acknowledge" % aid, {"note": "On my way"}, as_user="op@a.test")
        self.api("POST", "/api/alerts/%d/acknowledge" % aid, {}, as_user="op@a.test", expect=409)   # not open any more
        self.assertEqual(self.api("GET", "/api/alerts")["alerts"][0]["state"], "acknowledged")
        self.send(41, T0 + 30 * MIN, status="DARK")
        self.assertEqual(len(self.active("aed_status")), 1)              # acknowledged alert is not duplicated
        self.api("POST", "/api/alerts/%d/resolve" % aid, {"note": "Battery replaced"}, as_user="op@a.test")
        self.assertEqual(self.api("GET", "/api/alerts")["alerts"], [])
        hist = self.api("GET", "/api/alerts?state=resolved")["alerts"]
        self.assertEqual((hist[0]["resolved_how"], hist[0]["resolved_by_email"]), ("manual", "op@a.test"))
        self.send(42, T0 + 60 * MIN, status="DARK")                      # still broken: a new alert opens
        self.assertEqual(len(self.active("aed_status")), 1)
        self.assertNotEqual(self.active("aed_status")[0]["id"], aid)

    # ---------- notifications ----------
    def test_send_test_message_reports_success_and_the_reason_for_failure(self):
        from unittest import mock
        from central import notify
        body = {"emails": ["me@a.test"], "webhook_url": ""}
        with mock.patch.object(notify, "_send_mail") as m:
            r = self.api("POST", "/api/org/notify-test", body)
            self.assertEqual((r["ok"], r["sent"], r["errors"]), (True, ["e-mail"], []))
            self.assertEqual(m.call_args[0][1], ["me@a.test"])
        with mock.patch.object(notify, "_send_mail", side_effect=OSError("SMTP is not configured on the server")):
            r = self.api("POST", "/api/org/notify-test", body, now=T0 + 60)
            self.assertFalse(r["ok"])
            self.assertIn("SMTP is not configured", r["errors"][0])
        self.api("POST", "/api/org/notify-test", {"emails": [], "webhook_url": ""}, now=T0 + 120, expect=400)
        self.api("POST", "/api/org/notify-test", {"emails": [], "webhook_url": "http://x"}, now=T0 + 180, expect=400)
        with mock.patch.object(notify, "_send_mail"):
            self.api("POST", "/api/org/notify-test", body, now=T0 + 200)
            self.api("POST", "/api/org/notify-test", body, now=T0 + 201, expect=429)       # too soon after the last one
        self.add_user("viewer2@a.test", "viewer")
        self.api("POST", "/api/org/notify-test", body, as_user="viewer2@a.test", now=T0 + 300, expect=403)

    def test_notifications_are_queued_delivered_and_retried(self):
        s = self.api("GET", "/api/org/settings")["settings"]
        s["notify"]["webhook_url"] = "https://hooks.example.test/x"
        self.api("PUT", "/api/org/settings", {"settings": s})
        self.send(50, T0, status="ATTENTION")
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM notifications WHERE kind='opened'")["n"], 1)
        self.send(51, T0 + 30 * MIN, status="ATTENTION")
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM notifications")["n"], 1)   # no repeat while unchanged
        got = []

        def failing(url, payload):
            raise OSError("down")
        notify.deliver_pending(self.db, {}, T0 + 1, webhook=failing)
        n = self.db.one("SELECT state, attempts FROM notifications")
        self.assertEqual((n["state"], n["attempts"]), ("pending", 1))
        notify.deliver_pending(self.db, {}, T0 + 2, webhook=lambda u, p: got.append(p))          # backoff: too early
        self.assertEqual(got, [])
        notify.deliver_pending(self.db, {}, T0 + 3600, webhook=lambda u, p: got.append(p))
        self.assertEqual(got[0]["title"], "AED needs attention")
        self.assertEqual(got[0]["cabinet"], "Cab 1")
        self.send(52, T0 + 60 * MIN, status="READY")                                   # recovery notice
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM notifications WHERE kind='resolved'")["n"], 1)

    def test_unacknowledged_critical_alert_is_repeated(self):
        s = self.api("GET", "/api/org/settings")["settings"]
        s["notify"]["webhook_url"] = "https://hooks.example.test/x"
        self.api("PUT", "/api/org/settings", {"settings": s})
        self.send(60, T0, status="SERVICE")
        self.sched.tick(T0 + 3 * 3600 + 10)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM notifications WHERE kind='reminder'")["n"], 0)
        self.send(61, T0 + 4 * 3600 + 60, status="SERVICE")
        self.sched.tick(T0 + 4 * 3600 + 120)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM notifications WHERE kind='reminder'")["n"], 1)


if __name__ == "__main__":
    unittest.main()
