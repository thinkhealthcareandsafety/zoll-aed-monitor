#!/usr/bin/env python3
"""
ZOLL AED Plus: teach the camera to read the status window (green tick = ready, red X = not ready).

Four steps, all on the Pi, with the ZOLL in front of the camera (guide: docs/zoll-camera-training.md):

    python3 zolltrain.py find --stop-monitor              # 1. find the green tick and save the box around the window
    python3 zolltrain.py find --colour red --add          #    (later, while the X shows: grow the box to cover it too)
    python3 zolltrain.py collect tick --minutes 10        # 2. save close-ups of the window while it shows the tick
    python3 zolltrain.py collect x --minutes 10           #    ... and while it shows the X (batteries out)
    python3 zolltrain.py fit                              # 3. learn the rule from the close-ups, report how well it works
    python3 zolltrain.py live --minutes 10                # 4. watch the camera read the window, once a second

Add --stop-monitor to any step when the AED monitor is running (it holds the camera; it is started again at
the end). Run as your normal user. Collect in every light the cabinet will have (day, night, cabinet light,
sun on the glass): the rule is only as good as the close-ups it learned from.

Files (never uploaded to GitHub): data/zoll/box.json (the box, also used by zollcap.py),
data/zoll/train/<label>/*.png (close-ups) with a wider picture now and then, data/zoll/model.json (the rule),
data/zoll/find_preview.jpg (the whole picture with the box drawn on it).
Needs python3-numpy, python3-pil and rpicam-apps.
"""
import argparse
import json
import math
import os
import socket
import subprocess
import sys
import time

try:
    import numpy as np
except ImportError:
    sys.exit("numpy is needed: sudo apt install -y python3-numpy")
try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit("Pillow is needed: sudo apt install -y python3-pil")

VERSION = "1.0.0"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "aedmon_config.json")
ROOT = os.path.join(HERE, "data", "zoll")
BOX = os.path.join(ROOT, "box.json")
TRAIN = os.path.join(ROOT, "train")
MODEL = os.path.join(ROOT, "model.json")
LABELS = ("tick", "x", "blank")          # blank: the window shows neither (dark, covered, AED away)
FEATURES = ("green", "red", "green_minus_red", "bright", "sat")


def load_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# What the rule looks at: colour shares of the close-up (PIL HSV: hue, saturation, value 0..255)
# --------------------------------------------------------------------------
def masks(img):
    hsv = np.asarray(img.convert("RGB").convert("HSV")).astype(np.int16)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    vivid = (s >= 77) & (v >= 50)                         # saturation >= 0.3 and not too dark
    green = vivid & (h >= 53) & (h <= 120)                # 75 to 170 degrees
    red = vivid & ((h <= 14) | (h >= 234))                # below 20 or above 330 degrees
    return green, red, s, v


def features(img):
    """Numbers that describe one close-up of the window."""
    green, red, s, v = masks(img)
    g, r = float(green.mean()), float(red.mean())
    return {"green": round(g, 4), "red": round(r, 4), "green_minus_red": round(g - r, 4),
            "bright": round(float(v.mean()) / 255, 4), "sat": round(float(s.mean()) / 255, 4)}


def classify(model, f):
    """(label, confidence 0..1). 'unclear' when the close-up is far from everything learned, or between two labels."""
    vec = [(f[k] - model["mean"][k]) / model["std"][k] for k in FEATURES]
    dist = sorted((math.dist(vec, c), lab) for lab, c in model["centroids"].items())
    best_d, best = dist[0]
    second = dist[1][0] if len(dist) > 1 else best_d * 3 + 1
    conf = 1 - best_d / (best_d + second) if best_d + second else 1.0
    if best_d > model["max_dist"][best] * 1.5 or conf < model["min_conf"]:
        return "unclear", round(conf, 2)
    return best, round(conf, 2)


# --------------------------------------------------------------------------
# Camera: a few frames a second from rpicam-vid (YUV420), with the monitor's flip and zoom settings
# --------------------------------------------------------------------------
class Camera:
    def __init__(self, width=1280, height=960, fps=4, ev=0.0):
        cfg = (load_json(CONFIG, {}) or {}).get("camera", {})
        self.w, self.h = width - width % 64, height - height % 16
        cmd = ["rpicam-vid", "-t", "0", "-n", "--width", str(self.w), "--height", str(self.h),
               "--framerate", str(fps), "--ev", str(ev), "--codec", "yuv420", "-o", "-"]
        if cfg.get("flip", True):
            cmd += ["--hflip", "--vflip"]
        crop = cfg.get("crop") or [0.0, 0.0, 1.0, 1.0]
        if list(crop) != [0.0, 0.0, 1.0, 1.0]:
            cmd += ["--roi", ",".join("%.4f" % float(x) for x in crop)]
        self.cmd = cmd
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=1 << 20)

    def frame(self):
        """The next picture as an RGB image (None when the camera stopped)."""
        w, h = self.w, self.h
        buf = self.proc.stdout.read(w * h * 3 // 2)
        if not buf or len(buf) < w * h * 3 // 2:
            err = self.proc.stderr.read().decode(errors="replace").strip().splitlines() if self.proc.stderr else []
            msg = err[-1] if err else "no message"
            if any("in use" in e or "busy" in e.lower() for e in err):
                msg += "\nThe camera is used by another program: add --stop-monitor"
            sys.exit("The camera stopped: %s" % msg)
        a = np.frombuffer(buf, dtype=np.uint8)
        y = Image.fromarray(a[:w * h].reshape(h, w))
        u = Image.fromarray(a[w * h:w * h + w * h // 4].reshape(h // 2, w // 2)).resize((w, h))
        v = Image.fromarray(a[w * h + w * h // 4:].reshape(h // 2, w // 2)).resize((w, h))
        return Image.merge("YCbCr", (y, u, v)).convert("RGB")

    def close(self):
        self.proc.kill()
        self.proc.wait()


def box_pixels(box, size):
    w, h = size
    x0, y0 = int(box[0] * w), int(box[1] * h)
    return (x0, y0, max(x0 + 2, int((box[0] + box[2]) * w)), max(y0 + 2, int((box[1] + box[3]) * h)))


def need_box():
    b = load_json(BOX)
    if not b or "box" not in b:
        sys.exit("No box yet. First: python3 zolltrain.py find   (or set one: python3 zolltrain.py find --roi x,y,w,h)")
    return b["box"]


# --------------------------------------------------------------------------
# 1. find: where is the green tick (or the red X) in the picture?
# --------------------------------------------------------------------------
def find_blob(img, colour, grid=(48, 36)):
    """Box (parts of the picture) around the largest patch of the colour, or None. Works on a grid of cells:
    the cell with most of the colour, grown over touching cells that have at least a third as much."""
    green, red, _, _ = masks(img)
    m = green if colour == "green" else red
    gh, gw = grid[1], grid[0]
    H, W = m.shape
    cells = m[:H - H % gh, :W - W % gw].reshape(gh, H // gh, gw, W // gw).mean(axis=(1, 3))
    peak = float(cells.max())
    if peak < 0.05:
        return None, peak
    start = np.unravel_index(int(cells.argmax()), cells.shape)
    seen, todo = {start}, [start]
    while todo:
        cy, cx = todo.pop()
        for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
            if 0 <= ny < gh and 0 <= nx < gw and (ny, nx) not in seen and cells[ny, nx] >= peak / 3:
                seen.add((ny, nx))
                todo.append((ny, nx))
    ys = [p[0] for p in seen]
    xs = [p[1] for p in seen]
    return [min(xs) / gw, min(ys) / gh, (max(xs) + 1 - min(xs)) / gw, (max(ys) + 1 - min(ys)) / gh], peak


def grow(box, margin):
    x, y, w, h = box
    x0, y0 = max(0.0, x - w * margin), max(0.0, y - h * margin)
    x1, y1 = min(1.0, x + w * (1 + margin)), min(1.0, y + h * (1 + margin))
    return [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)]


def union(a, b):
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    x1, y1 = max(a[0] + a[2], b[0] + b[2]), max(a[1] + a[3], b[1] + b[3])
    return [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)]


def cmd_find(a, cam):
    if a.roi:
        box, how = a.roi, "given with --roi"
    else:
        found = []
        for _ in range(a.frames):
            b, peak = find_blob(cam.frame(), a.colour)
            if b:
                found.append(b)
        if len(found) < max(1, a.frames // 2):
            sys.exit("No clear %s patch found (seen in %d of %d pictures). Check that the ZOLL faces the camera, "
                     "the window shows the %s, and there is light. Or give the box: --roi x,y,w,h"
                     % (a.colour, len(found), a.frames, "tick" if a.colour == "green" else "X"))
        med = [float(np.median([b[i] for b in found])) for i in range(4)]
        box, how = grow(med, a.margin), "found the %s %s in %d of %d pictures" % (
            a.colour, "tick" if a.colour == "green" else "X", len(found), a.frames)
    old = (load_json(BOX) or {}).get("box")
    if a.add and old:
        box, how = union(old, box), how + ", added to the old box"
    img = cam.frame()
    preview = img.copy()
    d = ImageDraw.Draw(preview)
    px = box_pixels(box, img.size)
    for k in range(3):
        d.rectangle((px[0] - k, px[1] - k, px[2] + k, px[3] + k), outline=(255, 255, 0))
    os.makedirs(ROOT, exist_ok=True)
    preview.save(os.path.join(ROOT, "find_preview.jpg"), quality=90)
    close = img.crop(px)
    close.resize((close.width * 4, close.height * 4), Image.NEAREST).save(os.path.join(ROOT, "find_box.png"))
    save_json(BOX, {"box": box, "how": how, "camera": {"width": cam.w, "height": cam.h}, "time": time.strftime("%Y-%m-%d %H:%M:%S")})
    f = features(close)
    print("Box saved: x %.3f  y %.3f  w %.3f  h %.3f  (%s)" % (box[0], box[1], box[2], box[3], how))
    print("In pixels: %d,%d to %d,%d of %dx%d. Inside it now: green %.0f %%, red %.0f %%, brightness %.0f %%"
          % (px[0], px[1], px[2], px[3], img.width, img.height, f["green"] * 100, f["red"] * 100, f["bright"] * 100))
    print("Look at it before you collect:  data/zoll/find_preview.jpg (yellow box) and data/zoll/find_box.png (close-up)")
    print("Copy them to the PC:  scp %s@%s:%s/find_* ." % (os.environ.get("USER", "pi"), socket.gethostname(), ROOT))
    print("The box must hold the WHOLE window, where the tick AND the X appear. When the X shows, grow it:  "
          "python3 zolltrain.py find --colour red --add")


# --------------------------------------------------------------------------
# 2. collect: close-ups of the window with a label
# --------------------------------------------------------------------------
def cmd_collect(a, cam):
    box = need_box()
    folder = os.path.join(TRAIN, a.label)
    os.makedirs(folder, exist_ok=True)
    have = len([n for n in os.listdir(folder) if n.endswith(".png")])
    note = ("_" + "".join(c if c.isalnum() else "-" for c in a.light)) if a.light else ""
    end, n, last, wide = time.time() + a.minutes * 60, 0, 0.0, 0.0
    print("Collecting '%s' close-ups every %g s for %g min into %s (%d there already). Ctrl+C stops."
          % (a.label, a.every, a.minutes, folder, have))
    try:
        while time.time() < end:
            img = cam.frame()
            t = time.time()
            if t - last < a.every:
                continue
            last = t
            px = box_pixels(box, img.size)
            close = img.crop(px)
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(t)) + "-%03d" % (int(t * 1000) % 1000)
            close.save(os.path.join(folder, "%s%s.png" % (stamp, note)))
            if t - wide >= 60:                 # a wider picture once a minute: shows the light and anything in the way
                wide = t
                x0, y0, x1, y1 = px
                mx, my = (x1 - x0) * 2, (y1 - y0) * 2
                img.crop((max(0, x0 - mx), max(0, y0 - my), min(img.width, x1 + mx), min(img.height, y1 + my))).save(
                    os.path.join(folder, "%s%s_wide.jpg" % (stamp, note)), quality=85)
            n += 1
            f = features(close)
            print("\r%4d saved  green %5.1f %%  red %5.1f %%  brightness %3.0f %%   " % (
                n, f["green"] * 100, f["red"] * 100, f["bright"] * 100), end="", flush=True)
    except KeyboardInterrupt:
        pass
    print("\n%d close-ups saved (%d '%s' in total). Next: collect the other labels, then  python3 zolltrain.py fit"
          % (n, have + n, a.label))


# --------------------------------------------------------------------------
# 3. fit: learn the rule (the typical numbers of each label) and test it on close-ups it did not learn from
# --------------------------------------------------------------------------
def load_set():
    data = []
    if not os.path.isdir(TRAIN):
        return data
    for lab in sorted(os.listdir(TRAIN)):
        folder = os.path.join(TRAIN, lab)
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if name.endswith(".png"):
                try:
                    with Image.open(os.path.join(folder, name)) as im:
                        data.append((lab, name, features(im)))
                except OSError:
                    print("skipped an unreadable file: %s/%s" % (lab, name))
    return data


def train(rows, min_conf=0.6):
    labs = sorted({r[0] for r in rows})
    mean = {k: float(np.mean([r[2][k] for r in rows])) for k in FEATURES}
    std = {k: max(float(np.std([r[2][k] for r in rows])), 0.01) for k in FEATURES}
    model = {"version": VERSION, "features": list(FEATURES), "mean": mean, "std": std, "centroids": {}, "max_dist": {},
             "min_conf": min_conf, "counts": {}}
    for lab in labs:
        vecs = [[(r[2][k] - mean[k]) / std[k] for k in FEATURES] for r in rows if r[0] == lab]
        c = [float(x) for x in np.mean(vecs, axis=0)]
        model["centroids"][lab] = c
        model["max_dist"][lab] = max(0.5, float(np.percentile([math.dist(v, c) for v in vecs], 99)))
        model["counts"][lab] = len(vecs)
    return model


def cmd_fit(a):
    rows = load_set()
    labs = sorted({r[0] for r in rows})
    counts = {lab: sum(1 for r in rows if r[0] == lab) for lab in labs}
    print("Close-ups: " + (", ".join("%s %d" % kv for kv in counts.items()) or "none"))
    if len(labs) < 2 or min(counts.values()) < 5:
        sys.exit("Need at least 5 close-ups of at least two labels (tick and x). Collect more first.")
    print("\nTypical numbers per label (median):")
    print("  label   green %   red %   brightness %")
    for lab in labs:
        sub = [r[2] for r in rows if r[0] == lab]
        print("  %-6s  %6.1f   %6.1f   %6.0f" % (lab, 100 * np.median([f["green"] for f in sub]),
                                                 100 * np.median([f["red"] for f in sub]),
                                                 100 * np.median([f["bright"] for f in sub])))
    # test fairly: learn from 4 of every 5 close-ups and test on the fifth, five times over
    print("\nTest on close-ups it did not learn from (5 rounds):")
    wrong, total, conf = [], 0, {}
    for k in range(5):
        learn = [r for i, r in enumerate(rows) if i % 5 != k]
        test = [r for i, r in enumerate(rows) if i % 5 == k]
        if len({r[0] for r in learn}) < 2:
            continue
        m = train(learn, a.min_conf)
        for lab, name, f in test:
            got, c = classify(m, f)
            conf[(lab, got)] = conf.get((lab, got), 0) + 1
            total += 1
            if got != lab:
                wrong.append((lab, got, name, c))
    outs = labs + ["unclear"]
    print("  shown \\ read as " + "".join("%9s" % o for o in outs))
    for lab in labs:
        print("  %-16s" % lab + "".join("%9d" % conf.get((lab, o), 0) for o in outs))
    right = total - len(wrong)
    print("  right %d of %d (%.1f %%)" % (right, total, 100 * right / max(1, total)))
    danger = [w for w in wrong if w[1] == "tick"]
    if danger:
        print("  DANGER: %d close-ups read as 'tick' when they were not. Examples:" % len(danger))
        for lab, got, name, c in danger[:10]:
            print("    %s/%s read as tick (confidence %.2f)" % (lab, name, c))
    else:
        print("  No close-up was wrongly read as 'tick' (the dangerous mistake).")
    others = [w for w in wrong if w[1] != "tick"]
    for lab, got, name, c in others[:10]:
        print("    %s/%s read as %s (confidence %.2f)" % (lab, name, got, c))
    model = train(rows, a.min_conf)
    model.update(trained=time.strftime("%Y-%m-%d %H:%M:%S"), test_right=right, test_total=total, test_danger=len(danger))
    save_json(MODEL, model)
    print("\nRule saved in data/zoll/model.json (learned from all %d close-ups). Check it live:  python3 zolltrain.py live"
          % len(rows))
    if "x" not in labs:
        print("Note: no 'x' close-ups yet, so the rule cannot recognise the X. Collect them with the batteries out.")


# --------------------------------------------------------------------------
# 4. live: read the window once a second
# --------------------------------------------------------------------------
def cmd_live(a, cam):
    box = need_box()
    model = load_json(MODEL)
    if not model:
        sys.exit("No rule yet: collect close-ups, then  python3 zolltrain.py fit")
    end, last, prev, counts = time.time() + a.minutes * 60, 0.0, None, {}
    print("Reading the window once a second for %g min (Ctrl+C stops). Learned from: %s"
          % (a.minutes, ", ".join("%s %d" % kv for kv in model["counts"].items())))
    try:
        while time.time() < end:
            img = cam.frame()
            if time.time() - last < 1:
                continue
            last = time.time()
            f = features(img.crop(box_pixels(box, img.size)))
            lab, c = classify(model, f)
            counts[lab] = counts.get(lab, 0) + 1
            mark = "  <- changed" if prev is not None and lab != prev else ""
            print("%s  %-8s confidence %.2f   green %5.1f %%  red %5.1f %%  brightness %3.0f %%%s" % (
                time.strftime("%H:%M:%S"), lab, c, f["green"] * 100, f["red"] * 100, f["bright"] * 100, mark), flush=True)
            prev = lab
    except KeyboardInterrupt:
        pass
    print("Seconds read as: " + ", ".join("%s %d" % kv for kv in sorted(counts.items(), key=lambda kv: -kv[1])))


# --------------------------------------------------------------------------
def parse_box(text):
    try:
        v = [float(x) for x in text.split(",")]
        assert len(v) == 4 and all(0 <= x <= 1 for x in v) and v[2] > 0 and v[3] > 0
        return v
    except (ValueError, AssertionError):
        raise argparse.ArgumentTypeError("needs x,y,w,h as parts of the picture (0 to 1), e.g. 0.4,0.3,0.1,0.08")


def main():
    ap = argparse.ArgumentParser(description="Teach the camera to read the ZOLL AED Plus status window.",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n")[1])
    ap.add_argument("--stop-monitor", action="store_true", help="stop aed-monitor while the camera is needed")
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=960)
    ap.add_argument("--ev", type=float, default=0.0, help="exposure correction (default 0)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("find", help="find the window and save the box")
    p.add_argument("--colour", choices=("green", "red"), default="green", help="look for the green tick (default) or the red X")
    p.add_argument("--add", action="store_true", help="grow the saved box to also cover what is found now")
    p.add_argument("--margin", type=float, default=0.6, help="extra room around what was found, as a part of its size (default 0.6)")
    p.add_argument("--frames", type=int, default=8, help="pictures to look at (default 8)")
    p.add_argument("--roi", type=parse_box, help="set the box yourself: x,y,w,h as parts of the picture")
    p = sub.add_parser("collect", help="save labelled close-ups of the window")
    p.add_argument("label", choices=LABELS, help="what the window shows now: tick, x or blank")
    p.add_argument("--minutes", type=float, default=10)
    p.add_argument("--every", type=float, default=2, help="seconds between close-ups (default 2)")
    p.add_argument("--light", default="", help="a word about the light, kept in the file names (day, night, lamp ...)")
    p = sub.add_parser("fit", help="learn the rule and test it")
    p.add_argument("--min-conf", type=float, default=0.6, help="below this the answer is 'unclear' (default 0.6)")
    p = sub.add_parser("live", help="read the window once a second")
    p.add_argument("--minutes", type=float, default=10)
    a = ap.parse_args()

    if a.cmd == "fit":
        cmd_fit(a)
        return
    stopped = False
    if subprocess.run(["systemctl", "is-active", "--quiet", "aed-monitor"]).returncode == 0:
        if not a.stop_monitor:
            sys.exit("The AED monitor is running and holds the camera. Add --stop-monitor "
                     "(it is started again at the end), or: sudo systemctl stop aed-monitor")
        print("Stopping aed-monitor while the camera is used ...")
        if subprocess.run(["sudo", "systemctl", "stop", "aed-monitor"]).returncode != 0:
            sys.exit("Could not stop aed-monitor.")
        stopped = True
        time.sleep(2)
    cam = Camera(a.width, a.height, 4, a.ev)
    try:
        for _ in range(8):             # the first pictures are still adjusting their exposure
            cam.frame()
        {"find": cmd_find, "collect": cmd_collect, "live": cmd_live}[a.cmd](a, cam)
    finally:
        cam.close()
        if stopped:
            print("Starting aed-monitor again ...")
            subprocess.run(["sudo", "systemctl", "start", "aed-monitor"])


if __name__ == "__main__":
    main()
