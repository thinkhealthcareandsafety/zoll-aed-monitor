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


class MoveServerTests(AgentCase):
    """Moving cabinets to a new (cloud) server whose database is a copy of the old one."""

    def new_server(self, copy=True):
        import json
        from central.api import App
        from central.db import Database
        path = os.path.join(self.tmp.name, "new.db")
        if copy:
            dst = sqlite3.connect(path)
            self.db.conn.backup(dst)
            dst.close()
        db2 = Database(path)
        app2 = App(db2, self.tmp.name, {"allow_insecure": True})
        case, calls = self, []

        class T:
            url = "https://cloud.test"

            def __init__(self, url, key):
                self.url, self.key = url, key

            def post(self, p, obj=None, raw=None, **kw):
                body = raw if raw is not None else json.dumps(obj).encode()
                code, h, out = app2.handle("POST", p, {"Authorization": "Bearer " + self.key}, body, "3.3.3.3", case.t)
                calls.append(p)
                return code, json.loads(out)
        self.agent.transport_factory = T
        self.tr.url = "https://x.test"
        return db2, calls

    def test_cabinet_moves_only_when_the_new_server_knows_it(self):
        db2, calls = self.new_server(copy=True)
        self.api("POST", "/api/commands", {"type": "change_server", "args": {"url": "https://cloud.test/"}, "targets": {"cabinets": [self.cab]}})
        self.agent.poll()
        row = self.db.one("SELECT state,result FROM commands WHERE type='change_server'")
        self.assertEqual((row["state"], row["result"]), ("done", "now reporting to https://cloud.test"))   # answer reached the old server
        self.assertEqual(self.mon.cfg["central"]["url"], "https://cloud.test")
        self.assertEqual(db2.one("SELECT COUNT(*) n FROM commands WHERE state='done'")["n"], 0)          # nothing wrongly marked on the new one
        n = len(calls)
        self.agent.poll()
        self.assertEqual(len(calls), n + 1)                                                              # now talks to the new server
        db2.conn.close()

    def test_unknown_cabinet_on_new_server_keeps_the_old_address(self):
        db2, _ = self.new_server(copy=False)                                                             # empty database there
        self.api("POST", "/api/commands", {"type": "change_server", "args": {"url": "https://cloud.test"}, "targets": {"cabinets": [self.cab]}})
        self.agent.poll()
        self.assertEqual(self.mon.cfg["central"]["url"], "https://x.test")
        self.agent.poll()
        row = self.db.one("SELECT state,result FROM commands WHERE type='change_server'")
        self.assertEqual(row["state"], "failed")
        self.assertIn("did not accept", row["result"])
        db2.conn.close()

    def test_address_is_checked_and_admin_only(self):
        self.add_user("o@a.test", "operator")
        body = {"type": "change_server", "args": {"url": "https://cloud.test"}, "targets": {"cabinets": [self.cab]}}
        self.api("POST", "/api/commands", body, as_user="o@a.test", expect=403)
        for bad in ("http://cloud.test", "https://cloud.test/path", "ftp://x", "", "https://bad host"):
            self.api("POST", "/api/commands", dict(body, args={"url": bad}), expect=400)


class RelocateTests(CentralCase):
    def test_paths_from_a_windows_pc_are_found_in_the_new_data_folder(self):
        from central.db import relocate_files
        cab = self.make_cabinet()
        rel = os.path.join(self.tmp.name, "snapshots", "1", str(cab))
        os.makedirs(rel)
        with open(os.path.join(rel, "a.jpg"), "wb") as f:
            f.write(b"\xff\xd8\xff")
        self.db.run("INSERT INTO snapshots(org_id,cabinet_id,name,ts,tag,device_event_id,size,path,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (self.org, cab, "a.jpg", T0, "", None, 3, "C:\\Users\\X Y\\aed-monitor\\central_data\\snapshots\\1\\%d\\a.jpg" % cab, T0))
        self.db.run("INSERT INTO snapshots(org_id,cabinet_id,name,ts,tag,device_event_id,size,path,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (self.org, cab, "gone.jpg", T0, "", None, 3, "C:\\old\\snapshots\\1\\%d\\gone.jpg" % cab, T0))
        self.assertEqual(relocate_files(self.db, self.tmp.name), 1)
        paths = [r["path"] for r in self.db.q("SELECT path FROM snapshots ORDER BY name")]
        self.assertEqual(paths[0], os.path.join(rel, "a.jpg"))
        self.assertTrue(paths[1].startswith("C:\\old"))                      # missing file: left alone
        self.assertEqual(relocate_files(self.db, self.tmp.name), 0)          # nothing more to do


class HostedTests(CentralCase):
    """Hosting without a shell (Render): settings from environment variables, restore on start."""

    def archive(self, files):
        import io
        import tarfile
        path = os.path.join(self.tmp.name, "restore.tgz")
        with tarfile.open(path, "w:gz") as t:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
        return path

    def test_platform_port_and_mail_settings_from_environment(self):
        from unittest import mock
        from central.app import load_config
        env = {"PORT": "10000", "AEDC_DATA": "/var/data", "AEDC_SMTP_HOST": "smtp.example.com", "AEDC_SMTP_PORT": "465",
               "AEDC_SMTP_PASSWORD": "pw"}
        with mock.patch.dict(os.environ, env, clear=True):
            cfg = load_config(None)
        self.assertEqual((cfg["host"], cfg["port"], cfg["data_dir"]), ("0.0.0.0", 10000, "/var/data"))
        self.assertEqual(cfg["smtp"], {"host": "smtp.example.com", "port": 465, "password": "pw"})
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(load_config(None)["host"], "127.0.0.1")

    def test_restore_on_start_replaces_the_data_and_keeps_the_old(self):
        d = os.path.join(self.tmp.name, "data")
        os.makedirs(os.path.join(d, "snapshots"))
        open(os.path.join(d, "central.db"), "w").write("old")
        self.make_cabinet("Lobby")
        newdb = backup.make(self.db, self.tmp.name, T0)
        src = self.archive({"central.db": open(newdb, "rb").read(), "snapshots/1/a.jpg": b"jpg"})
        os.replace(src, os.path.join(d, "restore.tgz"))
        old = backup.restore_pending(d, T0)
        self.assertTrue(os.path.isfile(os.path.join(d, "snapshots/1/a.jpg")))
        self.assertEqual(open(os.path.join(old, "central.db")).read(), "old")
        c = sqlite3.connect(os.path.join(d, "central.db"))
        self.assertEqual(c.execute("SELECT name FROM cabinets").fetchone()[0], "Lobby")
        c.close()
        self.assertFalse(os.path.exists(os.path.join(d, "restore.tgz")))
        self.assertIsNone(backup.restore_pending(d))          # nothing more to do on the next start

    def test_bad_archive_keeps_the_current_data(self):
        d = os.path.join(self.tmp.name, "data")
        os.makedirs(d)
        open(os.path.join(d, "central.db"), "w").write("current")
        for files in ({"notes.txt": b"x"}, {"../evil.db": b"x", "central.db": b"x"}, {"central.db": b"not a database"}):
            os.replace(self.archive(files), os.path.join(d, "restore.tgz"))
            self.assertIsNone(backup.restore_pending(d))
            self.assertEqual(open(os.path.join(d, "central.db")).read(), "current")
            self.assertFalse(os.path.exists(os.path.join(d, "restore.tgz")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "evil.db")))
