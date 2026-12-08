"""Learning the AED beep: the analysis (beeplearn.py), the server command and the Pi agent's listening job.
    python3 -m unittest tests.test_central_beeplearn -v"""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest

import numpy as np

import beepcal
import beeplearn
import centralagent
from tests.test_central_agent import AgentCase

RATE = 8000


def make_sound(path, minutes, interval_min, chirps=6, gap=1.6, seed=1, others=8):
    """Noise, a burst of `chirps` rising chirps (2100 -> 3200 Hz, 0.12 s) every interval, and a few other tones."""
    total = int(minutes * 60)
    rng = np.random.default_rng(seed)
    x = rng.normal(0, 150, total * RATE)

    def tone(t0, f0, f1, d, amp):
        n = int(d * RATE)
        tt = np.arange(n) / RATE
        i = int(t0 * RATE)
        x[i:i + n] += amp * np.sin(2 * np.pi * (f0 * tt + (f1 - f0) * tt * tt / (2 * d))) * np.hanning(n)

    if interval_min:
        for b in range(30, total - 15, int(interval_min * 60)):
            for k in range(chirps):
                tone(b + k * gap, 2100, 3200, 0.12, 3000)
    for t in rng.uniform(5, total - 5, others):            # door clunks, other machines: a longer, lower tone
        tone(t, 1000, 1000, 0.5, 2500)
    np.clip(x, -32767, 32767).astype("<i2").tofile(path)


def make_like_the_cabinet(path, minutes, interval_min, seed=3, junk_every_min=0, junk_in_bursts=False, weak_first=False):
    """What the cabinet really recorded (2026-12-08): a very quiet microphone (noise rms about 4), 6 chirps
    10 s apart (one burst lasts 50 s), starting near 1900-2200 Hz and rising, some ending in an echo at a lower
    pitch, and many faint hiss blips at every pitch."""
    total = int(minutes * 60)
    rng = np.random.default_rng(seed)
    x = rng.normal(0, 4, total * RATE)

    def tone(t0, f0, f1, d, amp):
        n = int(d * RATE)
        tt = np.arange(n) / RATE
        i = int(t0 * RATE)
        x[i:i + n] += amp * np.sin(2 * np.pi * (f0 * tt + (f1 - f0) * tt * tt / (2 * d))) * np.hanning(n)

    for n, b in enumerate(range(40, total - 60, int(interval_min * 60))):
        if junk_in_bursts:                               # faint sounds of about the same pitch around the chirps
            for t in rng.uniform(b - 5, b + 55, 5):
                tone(t, 2150, 2150, 0.06, 40)
        for k in range(6):
            if weak_first and n == 0 and k % 2:          # the first burst: only 3 chirps loud enough
                continue
            t = b + k * 10
            tone(t, rng.uniform(1900, 2200), 3300, 0.12, 110)
            if k % 2:
                tone(t + 0.12, 1620, 1620, 0.06, 60)     # echo: the end pitch jumps down
    if junk_every_min:                                   # a faint sound near 1930 Hz in groups, more often than the AED
        for b in range(100, total - 70, int(junk_every_min * 60)):
            for t in sorted(rng.uniform(b, b + 50, 6)):
                tone(t, 1930, 1930, 0.06, 40)
    for t in rng.uniform(1, total - 1, total // 5):      # hiss blips, about 2x the noise
        tone(t, rng.uniform(800, 3800), 0, 0.05, 12)
    np.clip(x, -32767, 32767).astype("<i2").tofile(path)


def run_learn(path, **rule):
    pcm = beepcal.Pcm(path, RATE)
    floor, events = beepcal.analyse(pcm, lo=800)
    total = pcm.n / float(RATE)
    pcm.close()
    return beeplearn.learn(floor, events, total, path=path, **rule)


class AnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def test_finds_the_bursts_and_proposes_settings_that_hear_every_chirp(self):
        p = os.path.join(self.dir, "good.raw")
        make_sound(p, 16, 5)
        r = run_learn(p, chirps=6, burst_seconds=10, interval_minutes=5)
        self.assertTrue(r["ok"] and r["apply"], r["message"])
        self.assertEqual((r["bursts"], r["chirps_per_burst"], r["missed"]), (4, 6, 0))
        self.assertEqual(r["interval_minutes_heard"], 5.0)
        s = r["settings"]
        self.assertLessEqual(s["freq_min"], 2400)
        self.assertGreaterEqual(s["freq_max"], 3000)
        self.assertEqual(r["false_per_hour"], 0)
        self.assertIn("Heard 4 bursts", r["message"])

    def test_the_real_cabinet_sound(self):
        p = os.path.join(self.dir, "cabinet.raw")
        make_like_the_cabinet(p, 17, 5)
        r = run_learn(p, chirps=6, burst_seconds=60, interval_minutes=5)
        self.assertTrue(r["ok"] and r["apply"], r["message"])
        self.assertEqual((r["bursts"], r["chirps_per_burst"], r["missed"]), (4, 6, 0))
        s = r["settings"]
        self.assertTrue(1500 <= s["freq_min"] <= 2150 and 3000 <= s["freq_max"] <= 3900, s)     # covers 2195 Hz, where the monitor hears it
        self.assertLessEqual(r["false_per_hour"], 1)
        old = run_learn(p, chirps=6, burst_seconds=10, interval_minutes=5)    # the first try: wrong burst length
        self.assertFalse(old["apply"])

    def test_the_aed_wins_over_a_faint_sound_that_repeats_more_often(self):
        p = os.path.join(self.dir, "junk.raw")                   # second real run: 9 faint bursts every 5 min won
        make_like_the_cabinet(p, 64, 30, junk_every_min=5)
        r = run_learn(p, chirps=6, burst_seconds=60, interval_minutes=30)
        self.assertTrue(r["ok"] and r["apply"], r["message"])
        self.assertEqual((r["bursts"], r["interval_minutes_heard"], r["missed"]), (3, 30.0, 0))
        self.assertGreater(r["settings"]["loud_x"], 5)

    def test_faint_sounds_inside_bursts_do_not_lower_the_settings(self):
        p = os.path.join(self.dir, "inside.raw")                 # third real run: 2 of 4 bursts, loudness 2.5x
        make_like_the_cabinet(p, 64, 30, junk_every_min=5, junk_in_bursts=True, weak_first=True)
        r = run_learn(p, chirps=6, burst_seconds=60, interval_minutes=30)
        self.assertTrue(r["ok"] and r["apply"], r["message"])
        self.assertEqual(r["bursts"], 3)                         # the first one has only 3 chirps, still counted
        self.assertGreater(r["settings"]["loud_x"], 5)
        self.assertLessEqual(r["false_per_hour"], 1)

    def test_margin_leaves_room_either_side(self):
        s = {"freq_min": 1800, "freq_max": 3200, "snr": 20.0, "loud_x": 10.0, "sweep": 500, "max_len": 0.3}
        self.assertEqual(beeplearn.widen(s, 0.1), {"freq_min": 1700, "freq_max": 3300, "snr": 18.0, "loud_x": 9.0,
                                                   "sweep": 450, "max_len": 0.33})
        self.assertEqual(beeplearn.widen(s, 0), s)
        self.assertEqual(beeplearn.widen(dict(s, freq_max=3850, snr=3.2), 0.2)["freq_max"], 3900)   # never past what the monitor hears
        p = os.path.join(self.dir, "m.raw")
        make_sound(p, 16, 5)
        exact = run_learn(p, chirps=6, burst_seconds=10, interval_minutes=5, margin=0)
        loose = run_learn(p, chirps=6, burst_seconds=10, interval_minutes=5, margin=0.2)
        self.assertEqual(loose["settings"]["freq_min"], exact["settings"]["freq_min"] - 200)
        self.assertIn("margin +/-20%", loose["message"])

    def test_no_bursts_means_no_change(self):
        p = os.path.join(self.dir, "none.raw")
        make_sound(p, 6, 0)
        r = run_learn(p, chirps=6, burst_seconds=10, interval_minutes=5)
        self.assertFalse(r["ok"] or r["apply"])
        self.assertIn("No chirp bursts", r["message"])

    def test_bursts_off_the_rule_are_reported_but_not_applied(self):
        p = os.path.join(self.dir, "rule.raw")
        make_sound(p, 16, 5)
        r = run_learn(p, chirps=6, burst_seconds=10, interval_minutes=30)    # they come every 5 min, not 30
        self.assertTrue(r["ok"])
        self.assertFalse(r["apply"])
        self.assertIn("did not repeat every 30 min", r["message"])
        self.assertIsNotNone(r["settings"])

    def test_cli_prints_json(self):
        p = os.path.join(self.dir, "short.raw")
        np.zeros(RATE, "<i2").tofile(p)                                     # 1 s: too little sound
        import subprocess
        import sys
        out = subprocess.run([sys.executable, "beeplearn.py", "--file", p, "--json"], stdout=subprocess.PIPE,
                             cwd=os.path.dirname(os.path.abspath(beeplearn.__file__)))
        r = json.loads(out.stdout)
        self.assertEqual(out.returncode, 1)
        self.assertFalse(r["apply"])
        self.assertIn("Too little sound", r["message"])


class SameAsTheMonitorTests(unittest.TestCase):
    """beepsim must judge exactly like the monitor: run aedmon's real audio loop on a sound file (instead of the
    microphone) and compare the beeps it accepts with beepsim's, for several settings."""

    def real_monitor(self, path, audio):
        import io
        import aedmon

        class Stop(BaseException):
            pass
        data = open(path, "rb").read()

        class Proc:
            def __init__(self, *a, **k):
                self.stdout = io.BytesIO(data)

            def kill(self):
                pass

            def wait(self):
                pass

        class Fake:
            pass
        f = Fake()
        f.cfg = {"audio": dict(audio, enabled=True, device="test")}
        f.audio_restart, f.children, f.beeps, f.audio_tap = threading.Event(), {}, [], None
        f.clear_notice = lambda *a: None

        def end(*a):                                  # the sound file is finished
            raise Stop()
        f.set_notice = end
        got = []
        f._store_beep = lambda cur, last, rate, kind="": got.append((round(cur["a0"], 4), kind))
        f._log_beep = aedmon.Monitor._log_beep.__get__(f)
        f._rescan = aedmon.Monitor._rescan
        f._found = lambda ev, tn, last, rate, kind: got.append((round(ev["a0"], 4), kind))
        orig = aedmon.subprocess.Popen
        aedmon.subprocess.Popen = Proc
        try:
            aedmon.Monitor._audio_loop(f)
        except Stop:
            pass
        finally:
            aedmon.subprocess.Popen = orig
        return [t for t, kind in got if kind == ""]   # "rhythm"/"backfill" second looks only add beeps

    def test_same_beeps_as_the_monitor(self):
        import beepsim
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "x.raw")
            make_like_the_cabinet(p, 12, 5, junk_every_min=3, junk_in_bursts=True)
            for a in ({"freq_min": 1800, "freq_max": 3150, "snr": 6, "sweep": 250, "loud_x": 1.5, "min_rms": 50, "max_len": 0.4},
                      {"freq_min": 1600, "freq_max": 3500, "snr": 30, "sweep": 0, "loud_x": 5, "min_rms": 20, "max_len": 0.33},
                      {"freq_min": 1600, "freq_max": 3600, "snr": 20, "sweep": 300, "loud_x": 3, "min_rms": 10, "max_len": 0.5},
                      {"freq_min": 800, "freq_max": 3900, "snr": 3, "sweep": 0, "loud_x": 1.5, "min_rms": 0, "max_len": 1.0}):
                real = self.real_monitor(p, a)
                sim = [round(b["a0"], 4) for b in beepsim.simulate(p, a)]
                self.assertEqual(real, sim, a)
            self.assertGreater(len(sim), 10)
        finally:
            shutil.rmtree(d)


class LearnCommandTests(AgentCase):
    def setUp(self):
        super().setUp()
        self.agent.learn_scale = 0.01            # one "minute" lasts 0.6 s
        self.agent.learn_tick = 0.02
        self.sound = os.path.join(self.tmp.name, "sound.raw")

    def tearDown(self):
        self.agent.learn_stop.set()
        if self.agent.learn_thread:
            self.agent.learn_thread.join(60)
        super().tearDown()

    def send(self, expect=200, **args):
        return self.api("POST", "/api/commands", {"type": "learn_beep", "args": args, "targets": {"cabinets": [self.cab]}},
                        expect=expect)

    def poll(self):
        self.t += 61
        self.agent.poll()

    def cmd(self):
        return self.db.one("SELECT state,result,args_json FROM commands WHERE type='learn_beep'")

    def test_server_checks_the_rule(self):
        self.send()
        self.assertEqual(json.loads(self.cmd()["args_json"]),
                         {"minutes": 120, "chirps": 6, "burst_seconds": 60, "interval_minutes": 30})
        self.send(expect=400, minutes=10)
        self.send(expect=400, chirps=0)
        self.send(expect=400, minutes=40, interval_minutes=30)        # would hear only one burst
        self.send(expect=400, minutes=True)

    def test_listens_then_sets_the_detector_and_answers_once_finished(self):
        make_sound(self.sound, 16, 5)
        fed = []

        def record(path, seconds):                       # the microphone: copy the recording into the tap
            self.assertTrue(self.mon.cfg["audio"]["enabled"])
            shutil.copy(self.sound, path)
            fed.append(seconds)
        self.agent._learn_record = record
        self.send(minutes=30, interval_minutes=5)
        self.poll()
        self.assertTrue(self.agent.learning() or self.mon.updates)
        self.assertEqual(self.agent.results, [])         # no answer yet: it is still listening
        self.poll()                                      # redelivered while listening: ignored, not "already done"
        self.assertIn(self.cmd()["state"], ("delivered", "done"))
        self.agent.learn_thread.join(120)
        self.assertEqual(fed, [30 * 0.01])
        self.assertTrue(0.25 <= self.mon.updates[-1]["audio"]["max_len"] <= 1.1)
        self.assertEqual(self.mon.cfg["audio"]["freq_max"], self.mon.updates[-1]["audio"]["freq_max"])
        self.poll()
        c = self.cmd()
        self.assertEqual(c["state"], "done", c["result"])
        self.assertIn("Heard 4 bursts", c["result"])
        self.assertTrue(c["result"].endswith("Applied."))
        self.assertIn("catches 24 of 24 chirps, 0 false beeps", c["result"])   # checked with the monitor's detector
        self.assertNotIn("learn", self.agent.state)
        self.assertEqual([f for f in os.listdir(self.tmp.name) if f.startswith("beeplearn_")], [])   # sound deleted
        self.poll()
        self.assertNotIn("already done", self.cmd()["result"])

    def test_nothing_changes_when_no_beep_is_heard(self):
        make_sound(self.sound, 8, 0)
        self.agent._learn_record = lambda path, seconds: shutil.copy(self.sound, path)
        self.send(minutes=30, interval_minutes=5)
        self.poll()
        self.agent.learn_thread.join(120)
        self.poll()
        c = self.cmd()
        self.assertEqual(c["state"], "failed")
        self.assertIn("No chirp bursts", c["result"])
        self.assertEqual(self.mon.updates, [])

    def test_records_from_the_monitor_microphone(self):
        self.mon.audio_tap = None
        chunk = b"\x01\x00" * 400
        stop = threading.Event()

        def audio_loop():                               # what aedmon's audio loop does with the tap
            while not stop.is_set():
                tap = self.mon.audio_tap
                if tap is not None:
                    try:
                        tap.write(chunk)
                    except ValueError:
                        pass
                time.sleep(0.005)
        th = threading.Thread(target=audio_loop, daemon=True)
        th.start()
        p = os.path.join(self.tmp.name, "tap.raw")
        self.agent._learn_record(p, 0.3)
        stop.set()
        th.join(2)
        self.assertIsNone(self.mon.audio_tap)
        self.assertGreater(os.path.getsize(p), 0)
        self.assertEqual(os.path.getsize(p) % len(chunk), 0)

    def test_a_second_request_while_listening_is_refused(self):
        go = threading.Event()
        self.agent._learn_record = lambda path, seconds: go.wait(30)
        self.agent.run_command({"id": 901, "type": "learn_beep", "args": {}})
        self.agent.run_command({"id": 902, "type": "learn_beep", "args": {}})
        self.assertEqual(self.agent.results[-1]["id"], 902)
        self.assertFalse(self.agent.results[-1]["ok"])
        self.assertIn("already listening", self.agent.results[-1]["result"])
        go.set()
        self.agent.learn_thread.join(30)
        self.assertIn("no sound from the microphone", self.agent.results[-1]["result"])

    def test_a_restart_while_listening_is_reported(self):
        self.agent.state["learn"] = {"id": 77, "until": self.t + 3600, "file": os.path.join(self.tmp.name, "beeplearn_77.raw")}
        open(self.agent.state["learn"]["file"], "wb").close()
        self.agent.save_state()
        again = centralagent.CentralAgent(self.mon, transport=self.tr, clock=lambda: self.t, state_dir=self.tmp.name)
        self.assertEqual(again.results[-1]["id"], 77)
        self.assertFalse(again.results[-1]["ok"])
        self.assertIn("restart", again.results[-1]["result"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "beeplearn_77.raw")))
        again.outbox.db.close()


if __name__ == "__main__":
    unittest.main()
