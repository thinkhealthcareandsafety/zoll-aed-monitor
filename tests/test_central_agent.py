"""Pi-side agent: reporting interval, capture schedule and triggers, offline buffering, commands.
Runs the real agent against the real server code (no network, no camera):  python3 -m unittest tests.test_central_agent -v"""
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
import zipfile

import capture_policy as cp
import centralagent
from tests.central_helpers import CentralCase, T0

MIN = 60


class FakeStore:
    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE events(id INTEGER PRIMARY KEY, ts REAL, level TEXT, status TEXT, message TEXT, snapshot TEXT);
            CREATE TABLE minutes(ts REAL PRIMARY KEY, status TEXT, green REAL, red REAL, bright REAL, period REAL, beeps INTEGER);
            CREATE TABLE sysmin(ts REAL PRIMARY KEY, load1 REAL, cpu REAL, mem REAL, temp REAL, wifi REAL, fps REAL, dropped INTEGER, mon_cpu REAL);
            CREATE TABLE climate(ts REAL PRIMARY KEY, t_avg REAL, t_min REAL, t_max REAL, h_avg REAL, h_min REAL, h_max REAL);
            CREATE TABLE beeplog(ts REAL PRIMARY KEY, dur REAL, freq INTEGER, rms REAL, ratio REAL, gap REAL, kind TEXT);""")

    def _run(self, sql, args=(), fetch=False):
        cur = self.db.execute(sql, args)
        return cur.fetchall() if fetch else None


class FakeAlerter:
    def __init__(self):
        self.notices = []

    def notice(self, *a, **k):
        self.notices.append(a)


class FakeMon:
    def __init__(self, data_dir, url, key):
        self.data_dir = data_dir
        self.cfg = {"central": {"enabled": True, "url": url, "apikey": key}, "site": {"pads_expiry": "", "battery_expiry": ""},
                    "audio": {"enabled": True, "snr": 6, "min_rms": 300, "beeps_for_alert": 2},
                    "door": {"open_alert_minutes": 5}, "climate": {"temp_high_warn": 45.0, "temp_low_warn": 5.0}}
        self.store, self.alerter = FakeStore(), FakeAlerter()
        self.status, self.detail, self.beeps, self.audio_rms = "READY", "", [], 100.0
        self.door = {"state": "closed"}
        self.updates, self.restarted, self.shift = [], 0, 0.0

    @property
    def mono_now(self):                       # real time keeps moving (recording threads), tests can jump ahead
        return time.monotonic() + self.shift

    @mono_now.setter
    def mono_now(self, v):
        self.shift = v - time.monotonic()

    def beeps_in(self, now, secs):
        return sum(1 for b in self.beeps if now - b <= secs)

    def current_jpeg(self):
        return os.urandom(64)

    def save_snapshot(self, tag, prefer_flash=False):
        return "/tmp/x_%s.jpg" % tag

    def update_config(self, partial):
        self.updates.append(partial)
        for sec, kv in partial.items():
            self.cfg[sec].update(kv)

    def restart(self):
        self.restarted += 1


class LoopTransport:
    """Talks to the real server code in-process. down=True simulates no network; lose_reply=True: server
    processes the request but the answer never arrives."""

    def __init__(self, case, key):
        self.case, self.key, self.down, self.lose_reply, self.calls = case, key, False, False, []

    def post(self, path, obj=None, raw=None, **kw):
        if self.down:
            raise centralagent.TransportError("no route")
        code, out = self.case.device_post(self.key, path, obj, now=self.case.t, raw=raw)
        self.calls.append(path.split("?")[0])
        if self.lose_reply:
            raise centralagent.TransportError("reply lost")
        return code, out


class AgentCase(CentralCase):
    def setUp(self):
        super().setUp()
        self.t = T0                                    # the fake wall clock, shared by the agent and the server
        self.cab = self.make_cabinet("Pi cabinet")
        self.key = self.enroll(self.cab)
        self.mon = FakeMon(self.tmp.name, "https://x.test", self.key)
        self.tr = LoopTransport(self, self.key)
        self.agent = centralagent.CentralAgent(self.mon, transport=self.tr, clock=lambda: self.t, mono=lambda: self.mon.mono_now,
                                               state_dir=self.tmp.name, version="4.10.0")
        self.agent.jitter = 0
        self.agent.cfg["capture"]["schedule"]["enabled"] = False      # most tests are about reports only

    def tearDown(self):
        self.mon.mono_now += 10 ** 6              # let any recording finish
        if self.agent.rec:
            self.agent.rec[0].join(5)
        self.agent.outbox.db.close()
        self.mon.store.db.close()
        super().tearDown()

    def advance(self, seconds):
        self.t += seconds
        self.mon.mono_now += seconds
        self.agent.tick(self.t)

    def stored(self):
        return self.db.one("SELECT COUNT(*) n FROM readings WHERE cabinet_id=?", (self.cab,))["n"]


class ScheduledReportTests(AgentCase):
    def test_one_report_per_30_minute_slot_even_if_ticked_often(self):
        self.t = (T0 // 1800) * 1800 + 1800            # exactly on a slot boundary
        for _ in range(10):
            self.advance(5)                            # ten 5-second ticks inside one slot
        self.assertEqual(self.stored(), 1)
        self.advance(25 * MIN)
        self.assertEqual(self.stored(), 1)             # still the same slot
        self.advance(6 * MIN)                          # crosses into the next slot
        self.assertEqual(self.stored(), 2)

    def test_a_full_day_gives_48_reports(self):
        self.t = (T0 // 1800) * 1800
        for _ in range(24 * 60):
            self.advance(MIN)
        self.assertEqual(self.stored(), 49)            # the one sent at start-up + 48 slots (one report per 30 minutes)

    def test_report_content_comes_from_the_monitor_database(self):
        s = self.mon.store.db
        start = self.t - 1700
        for i in range(10):
            s.execute("INSERT INTO minutes(ts,status) VALUES(?,?)", (start + i * 60, "READY" if i < 8 else "ATTENTION"))
        s.execute("INSERT INTO climate(ts,t_avg,t_min,t_max,h_avg,h_min,h_max) VALUES(?,?,?,?,?,?,?)", (start + 60, 22.5, 21, 24, 41, 40, 43))
        s.execute("INSERT INTO beeplog(ts,dur,freq,rms,ratio,gap) VALUES(?,?,?,?,?,?)", (start + 100, .1, 2400, 500, 5, 10))
        s.execute("INSERT INTO events(id,ts,level,status,message) VALUES(1,?,?,?,?)", (start + 5, "warning", "DOOR", "Door opened"))
        self.agent.state["cursor"] = start
        self.advance(1)                                # first tick: a report is due
        r = self.db.one("SELECT * FROM readings")
        self.assertAlmostEqual(r["ready_share"], 0.8)
        self.assertEqual((r["temp_avg"], r["temp_max"], r["beeps"]), (22.5, 24, 1))
        self.assertEqual(self.db.one("SELECT message FROM events")["message"], "Door opened")

    def test_clock_not_yet_set_sends_nothing(self):
        self.agent.clock = lambda: 100000.0            # a Pi that thinks it is 1970 before NTP
        self.agent.tick()
        self.assertEqual(self.agent.outbox.count_reports(), 0)

    def test_urgent_change_is_pushed_immediately(self):
        self.t = (T0 // 1800) * 1800 + 1800
        self.advance(1)
        self.assertEqual(self.stored(), 1)
        self.mon.status, self.mon.detail = "ATTENTION", "Red flash"
        self.advance(10)                               # 10 s later, not 30 minutes later
        self.assertEqual(self.stored(), 2)
        self.assertEqual(self.db.one("SELECT urgent FROM reports ORDER BY id DESC")["urgent"], 1)
        self.assertEqual(len(self.db.q("SELECT 1 FROM alerts WHERE rule='aed_status' AND state='open'")), 1)
        self.mon.status = "READY"
        self.advance(30)                               # inside the 2-minute gap: recovery waits a little
        self.assertEqual(self.stored(), 2)
        self.advance(100)
        self.assertEqual(self.stored(), 3)
        self.assertEqual(self.db.q("SELECT 1 FROM alerts WHERE rule='aed_status' AND state!='resolved'"), [])

    def _start_with(self, cfg):
        self.api("PUT", "/api/cabinets/%d" % self.cab, {"config": cfg})
        self.t = (T0 // 1800) * 1800 + 1800
        self.advance(1)                                # first report: the cabinet receives the setting
        self.advance(1)
        return self.stored()

    def test_urgent_push_off_waits_for_the_scheduled_report(self):
        n = self._start_with({"urgent_push": {"enabled": False}})
        self.mon.status, self.mon.detail = "ATTENTION", "Red flash"
        self.advance(300)                              # a fault, but this cabinet may wait for its next report
        self.assertEqual(self.stored(), n)
        self.t += 1500
        self.advance(1)                                # the scheduled report carries it
        self.assertEqual(self.stored(), n + 1)
        self.assertEqual(len(self.db.q("SELECT 1 FROM alerts WHERE rule='aed_status' AND state='open'")), 1)

    def test_urgent_gap_is_configurable(self):
        n = self._start_with({"urgent_push": {"min_gap_seconds": 20}})
        self.mon.status, self.mon.detail = "ATTENTION", "Red flash"
        self.advance(10)
        self.mon.status = "READY"
        self.advance(30)                               # 20 s gap, not the default 120 s
        self.assertEqual(self.stored(), n + 2)

class OfflineBufferTests(AgentCase):
    def test_offline_reports_are_kept_and_uploaded_in_order_when_back(self):
        self.t = (T0 // 1800) * 1800
        self.tr.down = True
        for _ in range(4 * 60):                        # four hours without network
            self.advance(MIN)
        self.assertEqual(self.stored(), 0)
        self.assertEqual(self.agent.outbox.count_reports(), 9)         # start-up + 8 half-hours
        self.tr.down = False
        self.mon.mono_now += 1000                      # backoff over
        self.advance(MIN)
        self.assertEqual(self.agent.outbox.count_reports(), 0)
        self.assertEqual(self.stored(), 9)
        ts = [r["ts"] for r in self.db.q("SELECT ts FROM readings ORDER BY id")]
        self.assertEqual(ts, sorted(ts))
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM reports WHERE buffered=1")["n"], 8)   # all but the newest

    def test_backoff_avoids_hammering_the_network(self):
        self.tr.down = True
        self.t = (T0 // 1800) * 1800
        self.advance(1)
        calls = 0
        orig = self.tr.post

        def counting(*a, **k):
            nonlocal calls
            calls += 1
            return orig(*a, **k)
        self.tr.post = counting
        for _ in range(20):
            self.advance(5)
        self.assertLessEqual(calls, 2)

    def test_lost_reply_does_not_duplicate_data(self):
        self.t = (T0 // 1800) * 1800
        self.tr.lose_reply = True
        self.advance(1)                                # server stored it, the Pi never heard back
        self.assertEqual(self.stored(), 1)
        self.assertEqual(self.agent.outbox.count_reports(), 1)
        self.tr.lose_reply = False
        self.mon.mono_now += 1000
        self.advance(1)
        self.assertEqual((self.stored(), self.agent.outbox.count_reports()), (1, 0))

    def test_outbox_survives_a_restart(self):
        self.t = (T0 // 1800) * 1800
        self.tr.down = True
        self.advance(1)
        self.agent.outbox.db.close()
        again = centralagent.CentralAgent(self.mon, transport=self.tr, clock=lambda: self.t, mono=lambda: self.mon.mono_now,
                                          state_dir=self.tmp.name)
        self.assertEqual(again.outbox.count_reports(), 1)
        self.assertEqual(again.state["slot"], self.agent.state["slot"])       # no second report for the same slot
        again.outbox.db.close()
        self.agent.outbox = centralagent.Outbox(os.path.join(self.tmp.name, "central_outbox.db"))

    def test_outbox_is_bounded(self):
        for i in range(centralagent.MAX_OUTBOX_REPORTS + 5):
            self.agent.outbox.put_report({"report_id": "r-%08d" % i, "period_end": T0 + i})
        self.assertEqual(self.agent.outbox.count_reports(), centralagent.MAX_OUTBOX_REPORTS)
        self.assertEqual(self.agent.outbox.reports(1)[0]["report_id"], "r-%08d" % 5)    # oldest dropped first

    def test_revoked_key_stops_hammering(self):
        self.api("POST", "/api/cabinets/%d/revoke-device" % self.cab, {})
        self.t = (T0 // 1800) * 1800
        self.advance(1)
        self.assertGreaterEqual(self.agent.retry_at - self.mon.mono_now, 3500)


class CaptureTests(AgentCase):
    def test_policy_two_minutes_in_every_thirty(self):
        sched = {"enabled": True, "interval_minutes": 30, "duration_seconds": 120, "offset_minutes": 0}
        base = (T0 // 1800) * 1800
        on = [s for s in range(0, 3600) if cp.schedule_window(base + s, sched)]
        self.assertEqual(len(on), 240)                                  # 2 x 120 s in one hour
        self.assertEqual((on[0], on[119], on[120]), (0, 119, 1800))
        self.assertEqual(cp.schedule_window(base + 119, sched), (base, base + 120))
        self.assertIsNone(cp.schedule_window(base + 120, sched))
        self.assertEqual(cp.next_window_start(base + 120, sched), base + 1800)
        self.assertEqual(cp.schedule_window(base + 600, dict(sched, offset_minutes=10)), (base + 600, base + 720))
        self.assertIsNone(cp.schedule_window(base, dict(sched, enabled=False)))

    def test_trigger_gate_cooldown_and_daily_cap(self):
        g = cp.TriggerGate({"cooldown_seconds": 300, "max_clips_per_day": 3})
        self.assertEqual([g.allow(1000), g.allow(1100), g.allow(1400), g.allow(2000), g.allow(3000)],
                         [True, False, True, True, False])
        self.assertTrue(g.allow(1000 + 86400))                                  # new day, counter reset

    def test_beep_and_loud_trigger_functions(self):
        trig = {"enabled": True, "min_beeps": 2, "window_seconds": 60}
        self.assertFalse(cp.beep_trigger([90], 100, trig))
        self.assertTrue(cp.beep_trigger([60, 90], 100, trig))
        self.assertFalse(cp.beep_trigger([10, 90], 100, trig))                  # 10 is older than the window
        self.assertTrue(cp.loud_trigger(5000, {"enabled": True, "rms_threshold": 4000}))
        self.assertFalse(cp.loud_trigger(5000, {"enabled": False, "rms_threshold": 4000}))

    def test_scheduled_clip_is_recorded_and_uploaded(self):
        self.agent.cfg["capture"]["schedule"].update({"enabled": True, "duration_seconds": 1, "fps": 5.0})
        self.t = (T0 // 1800) * 1800                                            # start of a window
        self.agent.tick(self.t)
        self.agent.rec[0].join(5)
        self.assertEqual(self.agent.rec[2], "schedule")
        self.agent.tick(self.t + 1)                                             # flush
        self.mon.mono_now += 1000
        self.agent.tick(self.t + 2)
        clip = self.db.one("SELECT * FROM clips WHERE cabinet_id=?", (self.cab,))
        self.assertIsNotNone(clip)
        self.assertEqual(clip["reason"], "schedule")
        self.assertGreaterEqual(clip["frames"], 1)
        self.assertEqual(self.agent.outbox.count_clips(), 0)
        self.assertTrue(zipfile.is_zipfile(clip["path"]))

    def test_no_clip_outside_the_window(self):
        self.agent.cfg["capture"]["schedule"].update({"enabled": True, "duration_seconds": 120})
        self.t = (T0 // 1800) * 1800 + 600
        self.agent.tick(self.t)
        self.assertIsNone(self.agent.rec)

    def test_beep_trigger_records_once_per_event(self):
        self.agent.cfg["capture"]["triggers"]["beep"].update({"clip_seconds": 1})
        self.agent.cfg["capture"]["fps"] = 5.0
        self.t = (T0 // 1800) * 1800 + 600
        self.agent.tick(self.t)
        self.assertIsNone(self.agent.rec)
        self.mon.beeps.append(self.mon.mono_now - 5)                            # the microphone heard a beep
        self.agent.tick(self.t + 1)
        th = self.agent.rec[0]
        th.join(5)
        self.assertEqual(self.agent.rec[2], "beep")
        self.agent.tick(self.t + 2)                                             # still the same beep: no second clip
        self.assertIs(self.agent.rec[0], th)

    def test_door_and_status_triggers(self):
        self.agent.cfg["capture"]["triggers"]["door_open"].update({"clip_seconds": 1})
        self.agent.cfg["capture"]["fps"] = 5.0
        self.t = (T0 // 1800) * 1800 + 600
        self.agent.tick(self.t)
        self.mon.door["state"] = "open"
        self.agent.tick(self.t + 1)
        self.assertEqual(self.agent.rec[2], "door_open")

    def test_disabled_trigger_does_nothing(self):
        self.agent.cfg["capture"]["triggers"]["beep"]["enabled"] = False
        self.t = (T0 // 1800) * 1800 + 600
        self.mon.beeps.append(self.mon.mono_now)
        self.agent.tick(self.t)
        self.assertIsNone(self.agent.rec)


class RemoteControlTests(AgentCase):
    def test_platform_config_reaches_the_agent_and_the_monitor(self):
        self.api("PUT", "/api/cabinets/%d" % self.cab, {"config": {
            "capture": {"schedule": {"duration_seconds": 60, "interval_minutes": 15},
                        "triggers": {"beep": {"min_beeps": 3}}},
            "monitor": {"audio_snr": 9, "door_open_alert_minutes": 2}}})
        self.t = (T0 // 1800) * 1800
        self.advance(1)                                                          # report; the answer carries the config
        c = self.agent.cfg
        self.assertEqual((c["capture"]["schedule"]["duration_seconds"], c["capture"]["schedule"]["interval_minutes"],
                          c["capture"]["triggers"]["beep"]["min_beeps"]), (60, 15, 3))
        self.assertEqual((self.mon.cfg["audio"]["snr"], self.mon.cfg["door"]["open_alert_minutes"]), (9, 2))
        self.assertEqual(self.agent.state["config_version"], self.db.one("SELECT config_version FROM cabinets")["config_version"])
        with open(os.path.join(self.tmp.name, "central_state.json")) as f:     # remembered across restarts
            self.assertEqual(json.load(f)["config"]["capture"]["schedule"]["duration_seconds"], 60)
        self.assertFalse(self.api("GET", "/api/cabinets/%d" % self.cab)["config_applied"])   # confirmed at the next contact
        self.t += 1800
        self.advance(1)
        self.assertTrue(self.api("GET", "/api/cabinets/%d" % self.cab)["config_applied"])

    def test_report_interval_can_be_changed_from_the_platform(self):
        self.api("PUT", "/api/cabinets/%d" % self.cab, {"config": {"report_minutes": 10}})
        self.t = (T0 // 600) * 600
        self.advance(1)
        for _ in range(60):
            self.advance(MIN)
        self.assertEqual(self.stored(), 7)                                       # 1 hour at 10 minutes (+ the first)

    def test_commands_run_on_the_pi_and_results_go_back(self):
        self.api("POST", "/api/commands", {"type": "send_test_alert", "targets": {"cabinets": [self.cab]}})
        self.api("POST", "/api/commands", {"type": "restart_monitor", "targets": {"cabinets": [self.cab]}})
        self.api("POST", "/api/commands", {"type": "take_snapshot", "targets": {"cabinets": [self.cab]}})
        self.t = (T0 // 1800) * 1800
        self.advance(1)
        self.assertEqual(self.mon.alerter.notices[0][0], "central-test")
        self.assertEqual(len(self.agent.results), 3)
        self.agent.rec and self.agent.rec[0].join(5)
        self.t += 1800
        self.advance(1)                                                          # next report carries the results
        states = {r["type"]: r["state"] for r in self.db.q("SELECT type,state FROM commands")}
        self.assertEqual(states, {"send_test_alert": "done", "restart_monitor": "done", "take_snapshot": "done"})
        self.agent.rec and self.agent.rec[0].join(5)

    def test_unknown_command_fails_safely(self):
        self.agent.run_command({"id": 5, "type": "rm -rf /"})
        self.assertEqual(self.agent.results[-1], {"id": 5, "ok": False, "result": "unknown command"})

    def test_quick_polling_delivers_commands_between_reports(self):
        self.api("PUT", "/api/cabinets/%d" % self.cab, {"config": {"command_poll_seconds": 60}})
        self.t = (T0 // 1800) * 1800
        self.advance(1)
        self.api("POST", "/api/commands", {"type": "send_test_alert", "targets": {"cabinets": [self.cab]}})
        self.advance(90)
        self.assertTrue(self.mon.alerter.notices)
        self.assertIn("/api/v1/device/poll", self.tr.calls)

    def test_plain_http_url_is_refused(self):
        with self.assertRaises(ValueError):
            centralagent.Transport("http://central.example.com", "k")
        centralagent.Transport("http://127.0.0.1:8090", "k")


if __name__ == "__main__":
    unittest.main()
