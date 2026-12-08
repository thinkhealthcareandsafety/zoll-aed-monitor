"""Tests for the ZOLL AED Plus profile (no Raspberry Pi, no camera):  python3 -m unittest tests.test_zoll -v

Pictures are drawn here: a grey AED handle with a dark window that shows a green tick, a red X or nothing,
in changing light with noise. The rule is learned from such pictures exactly as zolltrain.py does."""
import copy
import json
import os
import random
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import numpy as np
    from PIL import Image, ImageDraw
except ImportError:            # pragma: no cover
    np = None
import aedmon  # noqa: E402
import zollwindow  # noqa: E402

W, H = 640, 480
BOX = [0.40, 0.36, 0.18, 0.16]        # parts of the picture, around the window


def scene(kind, light=1.0, seed=0):
    """A camera picture of the ZOLL handle; kind = tick, x or blank."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (W, H), (70, 70, 75))
    d = ImageDraw.Draw(img)
    d.rectangle((int(0.35 * W), int(0.28 * H), int(0.65 * W), int(0.60 * H)), fill=(200, 200, 195))
    x0, y0, x1, y1 = int(0.43 * W), int(0.39 * H), int(0.55 * W), int(0.49 * H)
    d.rectangle((x0, y0, x1, y1), fill=(40, 45, 45))
    if kind == "tick":
        d.line((x0 + 8, y0 + 24, x0 + 18, y0 + 34, x0 + 34, y0 + 8), fill=(40, 200, 60), width=5)
    elif kind == "x":
        d.line((x1 - 32, y0 + 6, x1 - 8, y0 + 36), fill=(210, 40, 40), width=5)
        d.line((x1 - 32, y0 + 36, x1 - 8, y0 + 6), fill=(210, 40, 40), width=5)
    a = np.asarray(img).astype(np.float32) * light
    a += np.random.default_rng(rnd.randrange(1 << 30)).normal(0, 5, a.shape)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def frame(kind, t, light=1.0, seed=0):
    w, h, y, u, v = aedmon.planes_from_image(scene(kind, light, seed))
    return aedmon.Frame(t, w, h, y, u, v)


def learn(folder):
    """Teach the rule from drawn close-ups (as zolltrain.py collect + fit), save box.json and model.json."""
    import zolltrain
    rows, k = [], 0
    for lab in ("tick", "x", "blank"):
        for i in range(30):
            k += 1
            img = scene(lab, light=0.5 + (i % 10) * 0.07, seed=k)
            rows.append((lab, "%s%d" % (lab, i), zollwindow.features(img.crop(zollwindow.box_pixels(BOX, img.size)))))
    model = zolltrain.train(rows)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "model.json"), "w") as f:
        json.dump(model, f)
    with open(os.path.join(folder, "box.json"), "w") as f:
        json.dump({"box": BOX, "camera": {"width": W, "height": H, "ev": 0.0}}, f)
    return model


class FakeStore:
    def event(self, *a, **k):
        pass


def make_monitor(data_dir, profile="zoll_aed_plus"):
    m = aedmon.Monitor.__new__(aedmon.Monitor)          # no camera, no threads
    m.cfg = copy.deepcopy(aedmon.DEFAULT_CONFIG)
    m.cfg["aed"]["profile"] = profile
    m.data_dir, m.demo, m.lock, m.store = data_dir, False, threading.RLock(), FakeStore()
    m.status, m.detail = "STARTING", ""
    m.beeps, m.light, m.cam_restart = [], None, threading.Event()
    m.zoll_dir = os.path.join(data_dir, "zoll")
    m.zoll = {"box": None, "model": None, "cam": dict(zollwindow.DEFAULT_CAMERA), "problem": "",
              "stamp": None, "checked": -1e9, "last": 0.0, "read": None, "label": None, "since": 0.0}
    m._zoll_reload(force=True)
    return m


def run(m, kind, start, seconds, light=1.0):
    """Feed one picture a second for `seconds`, let the status settle like _tick does; return the last status."""
    out = None
    for i in range(int(seconds)):
        t = start + i
        m._zoll_analyze(frame(kind, t, light, seed=int(t)))
        out = m._evaluate_zoll(t + 0.5)
        m.status, m.detail = out
    return out


@unittest.skipIf(np is None, "numpy is needed")
class Rule(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.model = learn(os.path.join(cls.tmp, "zoll"))

    def read(self, kind, light, seed):
        img = scene(kind, light, seed)
        return zollwindow.classify(self.model, zollwindow.features(img.crop(zollwindow.box_pixels(BOX, img.size))))[0]

    def test_reads_each_symbol_in_new_pictures(self):
        for kind in ("tick", "x", "blank"):
            for i, light in enumerate((0.55, 0.8, 1.1)):
                self.assertEqual(self.read(kind, light, 9000 + i), kind, "%s at light %.2f" % (kind, light))

    def test_never_calls_a_red_x_a_tick(self):
        wrong = [s for s in range(40) if self.read("x", 0.5 + (s % 8) * 0.08, 5000 + s) == "tick"]
        self.assertEqual(wrong, [])

    def test_crop_from_yuv_matches_the_picture(self):
        f = frame("tick", 0.0)
        img = zollwindow.crop_yuv(f.y, f.u, f.v, f.w, f.h, BOX)
        self.assertGreater(zollwindow.features(img)["green"], 0.01)

    def test_damaged_model_is_refused(self):
        folder = tempfile.mkdtemp()
        with open(os.path.join(folder, "box.json"), "w") as fh:
            json.dump({"box": BOX}, fh)
        with open(os.path.join(folder, "model.json"), "w") as fh:
            fh.write('{"centroids": {}}')
        box, model, cam, problem = zollwindow.load(folder)
        self.assertIsNone(model)
        self.assertIn("damaged", problem)


@unittest.skipIf(np is None, "numpy is needed")
class MonitorProfile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        learn(os.path.join(cls.tmp, "zoll"))

    def test_tick_gives_ready(self):
        m = make_monitor(self.tmp)
        self.assertEqual(run(m, "tick", 1000, 15)[0], "READY")

    def test_short_x_at_power_on_does_not_alarm(self):
        m = make_monitor(self.tmp)
        run(m, "tick", 1000, 15)
        self.assertEqual(run(m, "x", 1015, 6)[0], "READY")          # X for ~5 s when switched on
        self.assertEqual(run(m, "tick", 1021, 5)[0], "READY")

    def test_lasting_x_gives_attention_with_zoll_words(self):
        m = make_monitor(self.tmp)
        run(m, "tick", 1000, 15)
        status, detail = run(m, "x", 1015, 65)
        self.assertEqual(status, "ATTENTION")
        self.assertIn("Red X", detail)
        self.assertEqual(aedmon.status_info(m.cfg, "ATTENTION")[1], "AED not ready (red X)")

    def test_back_to_tick_gives_ready_again(self):
        m = make_monitor(self.tmp)
        run(m, "x", 1000, 65)
        self.assertEqual(run(m, "tick", 1065, 12)[0], "READY")

    def test_covered_window_gives_unclear(self):
        m = make_monitor(self.tmp)
        run(m, "tick", 1000, 15)
        self.assertEqual(run(m, "blank", 1015, 30)[0], "READY")     # not yet
        self.assertEqual(run(m, "blank", 1045, 100)[0], "UNCLEAR")

    def test_without_a_taught_rule_it_says_so(self):
        m = make_monitor(tempfile.mkdtemp())
        status, detail = m._evaluate_zoll(1.0)
        self.assertEqual(status, "NO_ROI")
        self.assertIn("zolltrain.py", detail)

    def test_camera_uses_the_training_picture(self):
        m = make_monitor(self.tmp)
        cmd, w, h = m._camera_cmd()
        self.assertEqual((w, h), (W, H))
        self.assertIn("yuv420", cmd)
        self.assertEqual(cmd[cmd.index("--framerate") + 1], "2")

    def test_no_flash_search_for_a_zoll(self):
        m = make_monitor(self.tmp)
        self.assertFalse(m.start_find(manual=True))


DEFIB = dict(aedmon.DEFAULT_CONFIG, aed={"profile": "defibtech_lifeline"})


class DefibtechUnchanged(unittest.TestCase):
    def test_default_profile_is_zoll(self):
        self.assertEqual(aedmon.DEFAULT_CONFIG["aed"]["profile"], "zoll_aed_plus")
        self.assertTrue(aedmon.is_zoll(aedmon.DEFAULT_CONFIG))
        self.assertFalse(aedmon.is_zoll(DEFIB))

    def test_defibtech_words_unchanged(self):
        for code in aedmon.STATUS:
            self.assertEqual(aedmon.status_info(DEFIB, code), aedmon.STATUS[code])

    def test_unknown_profile_falls_back(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, "c.json")
        with open(path, "w") as f:
            json.dump({"version": 3, "aed": {"profile": "something_else"}}, f)
        m = aedmon.Monitor.__new__(aedmon.Monitor)
        m.cfg_path = path
        self.assertEqual(m.load_config()["aed"]["profile"], "zoll_aed_plus")

    def test_defibtech_camera_command_unchanged(self):
        m = make_monitor(tempfile.mkdtemp(), profile="defibtech_lifeline")
        cmd, w, h = m._camera_cmd()
        c = aedmon.DEFAULT_CONFIG["camera"]
        self.assertEqual((w, h), (c["width"], c["height"]))
        self.assertEqual(cmd[cmd.index("--framerate") + 1], str(c["fps"]))
        self.assertEqual(cmd[cmd.index("--ev") + 1], str(c["ev"]))


if __name__ == "__main__":
    unittest.main()
