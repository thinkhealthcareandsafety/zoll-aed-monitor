"""Reading the ZOLL AED Plus status window (green tick = ready, red X = not ready) from a camera picture.

Shared by zolltrain.py (which learns the rule from labelled close-ups) and aedmon.py (which uses the rule
in a ZOLL cabinet), so both always read the window the same way. Needs numpy and Pillow.

The rule is deliberately simple: each close-up of the window is measured (share of clearly green pixels,
share of clearly red pixels, brightness, colour strength) and the rule decides on the green and red shares,
so a change of room light does not change the answer. model.json keeps the typical shares of each label
(tick, x, blank). A close-up gets the nearest label, or 'unclear' when it is
far from everything learned or lies between two labels. See docs/zoll-camera-training.md.
"""
import json
import math
import os

try:
    import numpy as np
except ImportError:          # the monitor still starts without numpy; the ZOLL profile then reports it
    np = None
from PIL import Image

FEATURES = ("green", "red", "green_minus_red", "bright", "sat")   # recorded for every close-up
RULE_FEATURES = ("green", "red")         # what the rule decides on: room light must not change the answer
LABELS = ("tick", "x", "blank")          # blank: the window shows neither (dark, covered, AED away)
DEFAULT_CAMERA = {"width": 1280, "height": 960, "ev": 0.0}


def masks(img):
    """Masks of clearly green and clearly red pixels, plus saturation and value (PIL HSV, 0..255)."""
    hsv = np.asarray(img.convert("RGB").convert("HSV")).astype(np.int32)   # s * v needs more than 16 bits
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    # clearly coloured: saturation >= 0.3 AND a real colour difference (max - min >= 40 of 255), so the noise
    # of dark pixels (a few levels, but a high ratio) does not count as colour
    vivid = (s >= 77) & (v >= 50) & (s * v >= 40 * 255)
    green = vivid & (h >= 53) & (h <= 120)                # 75 to 170 degrees
    red = vivid & ((h <= 14) | (h >= 234))                # below 20 or above 330 degrees
    return green, red, s, v


def features(img):
    """The five numbers that describe one close-up of the window."""
    green, red, s, v = masks(img)
    g, r = float(green.mean()), float(red.mean())
    return {"green": round(g, 4), "red": round(r, 4), "green_minus_red": round(g - r, 4),
            "bright": round(float(v.mean()) / 255, 4), "sat": round(float(s.mean()) / 255, 4)}


def classify(model, f):
    """(label, confidence 0..1). 'unclear' when the close-up is far from everything learned, or between two labels."""
    keys = model.get("features") or FEATURES
    vec = [(f[k] - model["mean"][k]) / model["std"][k] for k in keys]
    dist = sorted((math.dist(vec, c), lab) for lab, c in model["centroids"].items())
    best_d, best = dist[0]
    second = dist[1][0] if len(dist) > 1 else best_d * 3 + 1
    conf = 1 - best_d / (best_d + second) if best_d + second else 1.0
    if best_d > model["max_dist"][best] * 1.5 or conf < model["min_conf"]:
        return "unclear", round(conf, 2)
    return best, round(conf, 2)


def box_pixels(box, size):
    """Box given as parts of the picture (x, y, w, h from 0 to 1) -> pixel corners (x0, y0, x1, y1)."""
    w, h = size
    x0, y0 = int(box[0] * w), int(box[1] * h)
    return (x0, y0, min(w, max(x0 + 2, int((box[0] + box[2]) * w))), min(h, max(y0 + 2, int((box[1] + box[3]) * h))))


def crop_yuv(y, u, v, w, h, box):
    """RGB close-up of the box from one YUV420 picture (y: w*h bytes, u and v: (w/2)*(h/2) bytes each)."""
    x0, y0, x1, y1 = box_pixels(box, (w, h))
    x0, y0 = x0 & ~1, y0 & ~1
    x1, y1 = max(x0 + 2, x1 & ~1), max(y0 + 2, y1 & ~1)
    yi = Image.frombytes("L", (w, h), bytes(y)).crop((x0, y0, x1, y1))
    ui = Image.frombytes("L", (w // 2, h // 2), bytes(u)).crop((x0 // 2, y0 // 2, x1 // 2, y1 // 2)).resize(yi.size)
    vi = Image.frombytes("L", (w // 2, h // 2), bytes(v)).crop((x0 // 2, y0 // 2, x1 // 2, y1 // 2)).resize(yi.size)
    return Image.merge("YCbCr", (yi, ui, vi)).convert("RGB")


def _read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def valid_model(m):
    try:
        keys = m.get("features") or FEATURES
        return (isinstance(m, dict) and len(m["centroids"]) >= 2 and all(k in FEATURES for k in keys)
                and all(len(c) == len(keys) for c in m["centroids"].values())
                and all(k in m["mean"] and m["std"][k] > 0 for k in keys)
                and all(lab in m["max_dist"] for lab in m["centroids"]) and "min_conf" in m)
    except (KeyError, TypeError, AttributeError):
        return False


def load(folder):
    """The box, the rule and the camera settings the rule was learned with, from data/zoll/.
    Returns (box or None, model or None, camera dict, problem text or '')."""
    b = _read(os.path.join(folder, "box.json")) or {}
    m = _read(os.path.join(folder, "model.json"))
    box = b.get("box")
    cam = dict(DEFAULT_CAMERA, **{k: b.get("camera", {}).get(k) for k in DEFAULT_CAMERA if b.get("camera", {}).get(k) is not None})
    if np is None:
        return None, None, cam, "numpy is missing: sudo apt install -y python3-numpy"
    if not (isinstance(box, list) and len(box) == 4 and all(isinstance(x, (int, float)) for x in box)):
        return None, None, cam, "No box around the status window yet: python3 zolltrain.py find"
    if m is None:
        return box, None, cam, "The camera has not been taught yet: python3 zolltrain.py collect ..., then fit"
    if not valid_model(m):
        return box, None, cam, "data/zoll/model.json is damaged: run  python3 zolltrain.py fit  again"
    if "tick" not in m["centroids"]:
        return box, None, cam, "The rule has no 'tick' close-ups: collect some, then fit again"
    return box, m, cam, ""


def stamp(folder):
    """Changes whenever box.json or model.json changes (so the monitor reloads a newly taught rule)."""
    out = []
    for n in ("box.json", "model.json"):
        try:
            st = os.stat(os.path.join(folder, n))
            out.append((st.st_mtime, st.st_size))
        except OSError:
            out.append(None)
    return tuple(out)
