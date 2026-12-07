"""Operations: database backups, the server's self-watchdog, remote software update and safe command handling on the Pi.
python3 -m unittest tests.test_central_ops -v"""
import os
import sqlite3
import time

from central import backup
from central.app import Scheduler, Watchdog
from tests.central_helpers import CentralCase, T0
from tests.test_central_agent import AgentCase


class BackupTests(CentralCase):
    def test_backup_is_a_complete_consistent_copy(self):
        self.make_cabinet("Lobby")
        path = backup.make(self.db, self.tmp.name, T0)
        c = sqlite3.connect(path)
        self.assertEqual(c.execute("SELECT name FROM cabinets").fetchone()[0], "Lobby")
        self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        c.close()
        self.assertEqual(backup.last(self.db), T0)
        self.assertFalse(os.path.exists(path + ".part"))

    def test_old_backups_are_pruned(self):
        for i in range(5):
            backup.make(self.db, self.tmp.name, T0 + i * 86400, keep=3)
        files = backup.listing(self.tmp.name)
        self.assertEqual(len(files), 3)
        self.assertEqual(files[0]["name"], "central-%s.db" % time.strftime("%Y%m%d-%H%M%S", time.localtime(T0 + 4 * 86400)))

    def test_scheduler_makes_a_daily_backup(self):
        s = Scheduler(self.db, {}, self.tmp.name, backup_hours=24, webhook=lambda *a: None, mail=lambda *a: None)
        s.tick(T0)
        s.tick(T0 + 3600)
        self.assertEqual(len(backup.listing(self.tmp.name)), 1)          # not again within the day
        s.tick(T0 + 86400 + 60)
        self.assertEqual(len(backup.listing(self.tmp.name)), 2)
        off = Scheduler(self.db, {}, self.tmp.name, backup_hours=0, webhook=lambda *a: None, mail=lambda *a: None)
        off.tick(T0 + 5 * 86400)
        self.assertEqual(len(backup.listing(self.tmp.name)), 2)          # 0 = switched off

    def test_backup_api_admin_only_and_rate_limited(self):
        self.add_user("o@a.test", "operator")
        self.api("POST", "/api/platform/backup", {}, as_user="o@a.test", expect=403)
        r = self.api("POST", "/api/platform/backup", {})
        self.assertTrue(r["name"].startswith("central-"))
        self.api("POST", "/api/platform/backup", {}, now=T0 + 60, expect=429)
        h = self.api("GET", "/api/platform/health")
        self.assertEqual(h["backups"]["last"], T0)
        self.assertEqual(h["backups"]["files"][0]["name"], r["name"])


class WatchdogTests(CentralCase):
    def make(self, web_ok):
        self.exits = 0
        w = Watchdog(self.db, 1, probe=lambda: web_ok[0], exit_fn=lambda: setattr(self, "exits", self.exits + 1))
        w.started = T0 - 1000
        return w

    def tick(self, now):
        self.db.run("INSERT INTO meta(key,value) VALUES('last_tick',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(now),))

    def test_healthy_server_is_left_alone(self):
        ok = [True]
        w = self.make(ok)
        self.tick(T0)
        for i in range(10):
            self.assertTrue(w.check(T0 + 30))
        self.assertEqual(self.exits, 0)

    def test_hanging_web_server_is_restarted_after_four_failed_checks(self):
        ok = [False]
        w = self.make(ok)
        self.tick(T0)
        for _ in range(3):
            w.check(T0 + 10)
        self.assertEqual(self.exits, 0)                                   # one bad minute is tolerated...
        ok[0] = True
        w.check(T0 + 10)                                                  # ...and a good check resets the count
        ok[0] = False
        for _ in range(4):
            w.check(T0 + 10)
        self.assertEqual(self.exits, 1)

    def test_stuck_scheduler_counts_as_unhealthy(self):
        w = self.make([True])
        self.tick(T0)
        self.assertFalse(w.healthy(T0 + 600))
        w.started = T0 + 590                                              # just started: no tick expected yet
        self.assertTrue(w.healthy(T0 + 600))

    def test_probe_address_follows_the_listening_address(self):
        self.assertEqual(Watchdog(self.db, 1, "0.0.0.0").host, "127.0.0.1")
        self.assertEqual(Watchdog(self.db, 1, "100.64.1.2").host, "100.64.1.2")


class FakeUpdater:
    def __init__(self, result=None, fail=None):
        self.result, self.fail, self.applied, self.undone = result, fail, 0, 0

    def apply(self):
        self.applied += 1
        if self.fail:
            raise RuntimeError(self.fail)
        return self.result

    def undo(self):
        self.undone += 1
        return "abc1234  previous"


class RemoteSoftwareTests(AgentCase):
    def setUp(self):
        super().setUp()
        self.agent.restart_delay = 0

    def wait_restart(self):
        self.agent.restart_timer.join(5)

    def test_update_commands_are_admin_only(self):
        self.add_user("o@a.test", "operator")
        for t in ("update_software", "rollback_software"):
            self.api("POST", "/api/commands", {"type": t, "targets": {"cabinets": [self.cab]}}, as_user="o@a.test", expect=403)
            self.api("POST", "/api/commands", {"type": t, "targets": {"cabinets": [self.cab]}})

    def test_update_installs_restarts_and_reports_after_the_restart(self):
        self.mon.updater = FakeUpdater("def5678  new version")
        self.api("POST", "/api/commands", {"type": "update_software", "targets": {"cabinets": [self.cab]}})
        self.agent.poll()
        self.wait_restart()
        self.assertEqual((self.mon.updater.applied, self.mon.restarted), (1, 1))
        # a fresh agent after the restart: the result travels at its first contact, the command is not run again
        import centralagent
        again = centralagent.CentralAgent(self.mon, transport=self.tr, clock=lambda: self.t, mono=lambda: self.mon.mono_now,
                                          state_dir=self.tmp.name, version="4.12.0")
        self.assertEqual(again.results[0]["ok"], True)
        again.poll()                                  # sends the result; the server re-sends nothing that is done
        again.poll()
        again.outbox.db.close()
        row = self.db.one("SELECT state,result FROM commands")
        self.assertEqual(row["state"], "done")
        self.assertIn("def5678", row["result"])
        self.assertEqual((self.mon.updater.applied, self.mon.restarted), (1, 1))

    def test_already_newest_does_not_restart(self):
        self.mon.updater = FakeUpdater(None)
        self.agent.run_command({"id": 7, "type": "update_software"})
        self.assertIn("already the newest", self.agent.results[-1]["result"])
        self.assertIsNone(self.agent.restart_timer)

    def test_update_problem_is_reported_not_crashed(self):
        self.mon.updater = FakeUpdater(fail="files were edited on the Pi")
        self.agent.run_command({"id": 8, "type": "update_software"})
        self.assertEqual(self.agent.results[-1], {"id": 8, "ok": False, "result": "files were edited on the Pi"})
        self.assertEqual(self.mon.restarted, 0)

    def test_rollback(self):
        self.mon.updater = FakeUpdater()
        self.agent.run_command({"id": 9, "type": "rollback_software"})
        self.wait_restart()
        self.assertEqual((self.mon.updater.undone, self.mon.restarted), (1, 1))

    def test_restart_command_is_never_repeated(self):
        self.agent.run_command({"id": 11, "type": "restart_monitor"})
        self.wait_restart()
        self.agent.run_command({"id": 11, "type": "restart_monitor"})       # delivered again before the result arrived
        self.assertEqual(self.mon.restarted, 1)
        self.assertEqual(self.agent.results[-1]["result"], "already done")
