#!/usr/bin/env python3
"""
ZOLL AED Plus data capture: records everything the cabinet's sensors see and hear, so we can learn
how the ZOLL AED Plus really behaves before we write its detector (docs/zoll-aed-plus.md,
docs/zoll-capture.md). It does NOT judge or alert; it only records. The Defibtech monitor
(aedmon.py) is not changed by it.

    sudo systemctl stop aed-monitor                   # camera and microphone can only be used by one program
    python3 zollcap.py --label ready --minutes 30     # one test: "ready" for 30 minutes
    python3 zollcap.py --label weekly --hours 192     # long run: through a weekly self-test (8 days)
    python3 zollcap.py --note "batteries out"         # from a second SSH window: mark a moment in the running capture
    python3 zollcap.py --stop                         # from a second SSH window: stop the running capture
    python3 zollcap.py --report data/zoll/<folder>    # print the report of a finished capture again
    python3 zollcap.py --list                         # list the captures on this Pi
    sudo systemctl start aed-monitor                  # afterwards (or use --stop-monitor to do both)

While it runs you can also type a note and press Enter (it is stored with the time and a burst of
photos), or type  stop . Ctrl+C stops too. Everything goes into data/zoll/<date>_<label>/:

    session.json   settings, Pi model, software versions        events.csv   notes, door, button, changes
    camera.csv     one row a second: brightness and colour       frames.csv   every frame (short captures only)
                   of the whole picture and of the box
    sounds.csv     every sound: time, length, pitch, loudness   audio_level.csv  microphone level per minute
    climate.csv    temperature and humidity                     system.csv   Pi temperature, power, disk, load
    photos/        periodic photos, and on every event          audio/       full recording (WAV, 10 min pieces)
    clips/         a few seconds of sound around each event     report.txt   summary made at the end

Sensors are taken from aedmon_config.json (the same pins and devices as the monitor): camera
(crop, flip, the box around the status window), microphone (audio.device), door switch,
call button and the temperature sensor, each only when switched on there. Needs python3-numpy,
python3-pil, rpicam-apps and alsa-utils (all installed by install-pi.sh).
"""
import argparse
import collections
import csv
import datetime
import json
import os
import re
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
import wave

try:
    import numpy as np
except ImportError:
    sys.exit("numpy is needed: sudo apt install -y python3-numpy")
try:
    from PIL import Image
except ImportError:
    sys.exit("Pillow is needed: sudo apt install -y python3-pil")

import climate   # the monitor's own temperature sensor code (SHT4x, SHT3x, DHT22)

VERSION = "1.0.0"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "aedmon_config.json")
ROOT = os.path.join(HERE, "data", "zoll")
RUNNING = os.path.join(ROOT, "running.json")
INBOX = os.path.join(ROOT, "inbox.txt")
MIC_PINS = (18, 19, 20, 21)          # used by the I2S microphone and amplifier
MIN_FREE_MB = 500                    # stop saving photos and sound below this much free space
STOP_WORDS = ("stop", "q", "quit", "exit")


def now_iso(t=None):
    return datetime.datetime.fromtimestamp(time.time() if t is None else t).isoformat(timespec="milliseconds")


def load_config():
    try:
        with open(CONFIG) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def run_text(cmd, timeout=4):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def read_file(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def free_mb(path):
    try:
        st = os.statvfs(path)
        return st.f_bavail * st.f_frsize / 1e6
    except (OSError, AttributeError):
        return 1e9


# --------------------------------------------------------------------------
# One capture session: the folder, the CSV files and the shared state
# --------------------------------------------------------------------------
class Session:
    def __init__(self, folder, args, cfg):
        self.dir, self.args, self.cfg = folder, args, cfg
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.media_ok = True                 # False when the disk is nearly full
        self.photo_req = collections.deque() # (reason, burst count) for the camera thread
        self.counts = collections.Counter()
        self.status = {}                     # last values, for the one-line progress display
        self.started = time.time()
        for sub in ("photos", "clips", "audio"):
            os.makedirs(os.path.join(folder, sub), exist_ok=True)
        self._files, self._writers = {}, {}

    def csv(self, name, header):
        with self.lock:
            if name not in self._writers:
                path = os.path.join(self.dir, name)
                new = not os.path.exists(path)
                f = open(path, "a", newline="")
                w = csv.writer(f)
                if new:
                    w.writerow(header)
                self._files[name], self._writers[name] = f, w
            return self._writers[name], self._files[name]

    def row(self, name, header, values):
        w, f = self.csv(name, header)
        with self.lock:
            w.writerow(values)
            f.flush()

    def event(self, kind, detail="", photo=0):
        t = time.time()
        self.row("events.csv", ["time", "epoch", "kind", "detail"], [now_iso(t), "%.3f" % t, kind, detail])
        self.counts["event:" + kind] += 1
        if kind in ("note", "door", "button", "error", "light", "scene", "sound", "disk", "window"):
            print("\r%s  %-7s %s%s" % (time.strftime("%H:%M:%S"), kind, detail, " " * 10), flush=True)
        if photo:
            self.photo_req.append((kind, photo))

    def close(self):
        with self.lock:
            for f in self._files.values():
                f.close()
            self._files.clear()
            self._writers.clear()


# --------------------------------------------------------------------------
# Camera: YUV420 frames from rpicam-vid; numbers every frame, photos now and then
# --------------------------------------------------------------------------
def colour_stats(y, u, v):
    """Mean R, G, B and the share of clearly red and clearly green pixels of a YUV area (y at full size,
    u and v at half size; all uint8). Loose limits on purpose: the ZOLL window is not a bright LED."""
    ys = y[::2, ::2][:u.shape[0], :u.shape[1]].astype(np.float32)
    uu = u[:ys.shape[0], :ys.shape[1]].astype(np.float32) - 128
    vv = v[:ys.shape[0], :ys.shape[1]].astype(np.float32) - 128
    r = ys + 1.402 * vv
    g = ys - 0.344 * uu - 0.714 * vv
    b = ys + 1.772 * uu
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    d = np.where(mx - mn == 0, 1, mx - mn)
    sat = np.where(mx > 0, (mx - mn) / np.where(mx > 0, mx, 1), 0)
    hue = np.where(mx == r, (60 * (g - b) / d) % 360, np.where(mx == g, 60 * (b - r) / d + 120, 60 * (r - g) / d + 240))
    vivid = (sat >= 0.3) & (mx >= 50)
    red = vivid & ((hue < 20) | (hue > 330))
    green = vivid & (hue >= 75) & (hue <= 170)
    return (float(np.clip(r, 0, 255).mean()), float(np.clip(g, 0, 255).mean()), float(np.clip(b, 0, 255).mean()),
            float(red.mean()), float(green.mean()))


def box_colour(red, green):
    """Name the colour of the box from the shares of red and green pixels (2 % of the box is enough)."""
    if green >= 0.02 and green >= red * 2:
        return "green"
    if red >= 0.02 and red >= green * 2:
        return "red"
    if green >= 0.02 and red >= 0.02:
        return "red+green"
    return "no colour"


def yuv_to_image(y, u, v):
    w, h = y.shape[1], y.shape[0]
    ui = Image.fromarray(np.ascontiguousarray(u)).resize((w, h))
    vi = Image.fromarray(np.ascontiguousarray(v)).resize((w, h))
    return Image.merge("YCbCr", (Image.fromarray(np.ascontiguousarray(y)), ui, vi)).convert("RGB")


def camera_thread(s):
    a, c = s.args, s.cfg.get("camera", {})
    w, h = a.width - a.width % 64, a.height - a.height % 16
    cmd = ["rpicam-vid", "-t", "0", "-n", "--width", str(w), "--height", str(h), "--framerate", str(a.fps),
           "--ev", str(a.ev), "--codec", "yuv420", "-o", "-"]
    if c.get("flip", True):
        cmd += ["--hflip", "--vflip"]
    crop = c.get("crop") or [0.0, 0.0, 1.0, 1.0]
    if list(crop) != [0.0, 0.0, 1.0, 1.0]:
        cmd += ["--roi", ",".join("%.4f" % float(x) for x in crop)]
    trained = None                       # the box found by  zolltrain.py find  comes before the monitor's box
    try:
        with open(os.path.join(ROOT, "box.json")) as f:
            trained = json.load(f).get("box")
    except (OSError, ValueError):
        pass
    roi = a.roi or trained or (s.cfg.get("detection") or {}).get("roi")
    box = None
    if roi:
        bx0, by0 = int(roi[0] * w) & ~1, int(roi[1] * h) & ~1
        bx1, by1 = max(bx0 + 2, int((roi[0] + roi[2]) * w)), max(by0 + 2, int((roi[1] + roi[3]) * h))
        box = (bx0, by0, min(bx1, w), min(by1, h))
    s.event("camera", "start %dx%d %d fps ev %s box %s: %s" % (w, h, a.fps, a.ev, box or "none (whole picture only)",
                                                               " ".join(cmd)))
    size = w * h * 3 // 2
    if not shutil.which("rpicam-vid"):
        s.event("error", "rpicam-vid is not installed: sudo apt install -y rpicam-apps")
        return
    head = ["time", "epoch", "frames", "y_mean", "y_min", "y_max", "box_y_mean", "box_y_min", "box_y_max",
            "box_r", "box_g", "box_b", "box_red_share", "box_green_share", "red_share", "green_share"]
    fhead = ["epoch", "y_mean", "box_y_mean", "box_red_share", "box_green_share"]
    backoff = 2
    while not s.stop.is_set():
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=1 << 20)
        sec, acc, last_photo, prev_small, last_scene, last_light = None, [], 0.0, None, 0.0, 0.0
        base = collections.deque(maxlen=30)        # box brightness of the last 30 seconds
        burst = 0
        seen_cols, window_col = collections.deque(maxlen=3), s.status.get("window")
        try:
            while not s.stop.is_set():
                buf = proc.stdout.read(size)
                if not buf or len(buf) < size:
                    break
                t = time.time()
                arr = np.frombuffer(buf, dtype=np.uint8)
                y = arr[:w * h].reshape(h, w)
                u = arr[w * h:w * h + w * h // 4].reshape(h // 2, w // 2)
                v = arr[w * h + w * h // 4:].reshape(h // 2, w // 2)
                ym = float(y[::4, ::4].mean())
                if box:
                    x0, y0, x1, y1 = box
                    by = y[y0:y1, x0:x1]
                    bym = float(by.mean())
                    br, bg, bb, bred, bgreen = colour_stats(by, u[y0 // 2:y1 // 2, x0 // 2:x1 // 2],
                                                            v[y0 // 2:y1 // 2, x0 // 2:x1 // 2])
                else:
                    bym, br, bg, bb, bred, bgreen = ym, 0.0, 0.0, 0.0, 0.0, 0.0
                if s.args.fast_log:
                    s.row("frames.csv", fhead, ["%.3f" % t, "%.1f" % ym, "%.1f" % bym, "%.4f" % bred, "%.4f" % bgreen])
                cur = int(t)
                if sec is not None and cur != sec and acc:
                    _, _, _, red, green = colour_stats(y[::4, ::4], u[::4, ::4], v[::4, ::4])
                    ys_ = [x[0] for x in acc]
                    bs_ = [x[1] for x in acc]
                    last = acc[-1]
                    s.row("camera.csv", head, [now_iso(sec), sec, len(acc), "%.1f" % statistics.mean(ys_),
                                               "%.1f" % min(ys_), "%.1f" % max(ys_), "%.1f" % statistics.mean(bs_),
                                               "%.1f" % min(bs_), "%.1f" % max(bs_), "%.0f" % last[2], "%.0f" % last[3],
                                               "%.0f" % last[4], "%.4f" % max(x[5] for x in acc),
                                               "%.4f" % max(x[6] for x in acc), "%.4f" % red, "%.4f" % green])
                    s.status.update(fps=len(acc), box=statistics.mean(bs_), red=max(x[5] for x in acc),
                                    green=max(x[6] for x in acc))
                    # the box got much brighter or darker than in the last half minute: a light, a flash, a change
                    if box and len(base) >= 5:
                        ref = statistics.median(base)
                        if (max(bs_) - ref > a.light_delta or ref - min(bs_) > a.light_delta) and t - last_light > 10:
                            last_light = t
                            s.event("light", "box brightness %.0f..%.0f, usual %.0f (red %.3f, green %.3f)" % (
                                min(bs_), max(bs_), ref, max(x[5] for x in acc), max(x[6] for x in acc)), photo=3)
                    base.append(statistics.mean(bs_))
                    # the colour of the window changed (green check <-> red X) and stayed for 3 s: log it with photos
                    if box:
                        col = box_colour(statistics.median(x[5] for x in acc), statistics.median(x[6] for x in acc))
                        seen_cols.append(col)
                        if len(seen_cols) >= 3 and len(set(list(seen_cols)[-3:])) == 1 and col != window_col:
                            s.event("window", ("%s (at start)" % col) if window_col is None else
                                    "%s -> %s" % (window_col, col), photo=0 if window_col is None else 4)
                            window_col = col
                            s.status["window"] = col
                    acc = []
                sec = cur
                acc.append((ym, bym, br, bg, bb, bred, bgreen))
                # whole picture changed a lot (door, a hand, the AED taken out): a photo, at most every 30 s
                small = y[::16, ::16].astype(np.int16)
                if prev_small is not None and t - last_scene > 30:
                    if float(np.abs(small - prev_small).mean()) > a.scene_delta:
                        last_scene = t
                        s.event("scene", "picture changed (%.0f)" % float(np.abs(small - prev_small).mean()), photo=1)
                if prev_small is None or int(t * 2) % 2 == 0:
                    prev_small = small
                # photos: periodic, and the ones the other threads asked for (bursts: one every 0.5 s)
                reason = None
                if s.photo_req and not burst:
                    reason, burst = s.photo_req.popleft()
                    burst_reason, burst_next = reason, 0.0
                if burst and t >= burst_next:
                    reason, burst, burst_next = burst_reason, burst - 1, t + 0.5
                elif a.photo_every and t - last_photo >= a.photo_every:
                    reason = "periodic"
                else:
                    reason = None
                if reason and s.media_ok:
                    last_photo = t if reason == "periodic" else last_photo
                    name = "%s_%03d_%s.jpg" % (time.strftime("%Y%m%d-%H%M%S", time.localtime(t)),
                                               int(t * 1000) % 1000, reason)
                    try:
                        img = yuv_to_image(y, u, v)
                        img.save(os.path.join(s.dir, "photos", name), quality=a.quality)
                        s.counts["photos"] += 1
                        if box and reason != "periodic":
                            img.crop(box).resize(((box[2] - box[0]) * 3, (box[3] - box[1]) * 3)).save(
                                os.path.join(s.dir, "photos", name.replace(".jpg", "_box.jpg")), quality=95)
                    except Exception as e:
                        s.event("error", "photo failed: %s" % e)
                s.counts["frames"] += 1
            backoff = 2
        except Exception as e:
            s.event("error", "camera: %s" % e)
        finally:
            proc.kill()
            err = proc.stderr.read().decode(errors="replace")[-600:] if proc.stderr else ""
            proc.wait()
        if s.stop.is_set():
            break
        s.event("error", "camera stopped, starting again in %d s. %s" % (
            backoff, err.strip().splitlines()[-1] if err.strip() else "(no message)"))
        if "pipeline handler in use" in err or "busy" in err.lower():
            s.event("error", "the camera is used by another program. Stop the monitor: sudo systemctl stop aed-monitor")
        s.stop.wait(backoff)
        backoff = min(backoff * 2, 60)


# --------------------------------------------------------------------------
# Microphone: every sound above the room noise is measured and stored; full recording or clips
# --------------------------------------------------------------------------
class WavPieces:
    """Full recording in WAV files of `minutes` each."""

    def __init__(self, folder, rate, minutes=10):
        self.folder, self.rate, self.limit = folder, rate, int(rate * 60 * minutes)
        self.f, self.n, self.idx = None, 0, 0

    def write(self, pcm_bytes):
        if self.f is None or self.n >= self.limit:
            self.close()
            name = "rec_%s.wav" % time.strftime("%Y%m%d-%H%M%S")
            self.f = wave.open(os.path.join(self.folder, name), "wb")
            self.f.setnchannels(1)
            self.f.setsampwidth(2)
            self.f.setframerate(self.rate)
            self.n = 0
            self.idx += 1
        self.f.writeframes(pcm_bytes)
        self.n += len(pcm_bytes) // 2

    def close(self):
        if self.f:
            self.f.close()
            self.f = None


def save_clip(path, rate, pcm):
    with wave.open(path, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(pcm.astype(np.int16).tobytes())


def audio_thread(s):
    a = s.args
    rate, blk = a.rate, a.rate // 20                     # 50 ms blocks
    dev = a.mic or (s.cfg.get("audio") or {}).get("device") or "default"
    cmd = ["arecord", "-q", "-D", dev, "-f", "S16_LE", "-r", str(rate), "-c", "1", "-t", "raw"]
    if not shutil.which("arecord"):
        s.event("error", "arecord is not installed: sudo apt install -y alsa-utils")
        return
    s.event("audio", "start %s, %d Hz, %s: %s" % (dev, rate, a.audio, " ".join(cmd)))
    head = ["time", "epoch", "seconds", "pitch_hz", "pitch_start_hz", "pitch_end_hz", "pitch_min_hz", "pitch_max_hz",
            "tone", "loudness", "noise", "x_noise", "gap_s", "clip"]
    lhead = ["time", "noise", "loudest", "sounds"]
    hann = np.hanning(blk)
    freqs = np.fft.rfftfreq(blk, 1.0 / rate)
    band = (freqs >= 200) & (freqs <= min(rate / 2 - 100, 8000))
    pre = collections.deque(maxlen=int(3 / 0.05))         # 3 s before a sound
    backoff = 2
    while not s.stop.is_set():
        pieces = WavPieces(os.path.join(s.dir, "audio"), rate) if a.audio == "full" else None
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        floor, cur, quiet, last_end, post, clip_buf, warm = None, None, 0, None, 0, None, []
        minute, m_loud, m_n = int(time.time() // 60), 0.0, 0
        try:
            while not s.stop.is_set():
                raw = proc.stdout.read(blk * 2)
                if not raw or len(raw) < blk * 2:
                    break
                t = time.time()
                if pieces and s.media_ok:
                    pieces.write(raw)
                x = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                x -= x.mean()                                  # the I2S microphone has a DC offset
                rms = float(np.sqrt((x * x).mean()))
                spec = np.abs(np.fft.rfft(x * hann)) ** 2
                sb = spec[band]
                k = int(np.argmax(sb))
                pitch = float(freqs[band][k])
                tone = float(sb[k] / (sb.mean() + 1e-9))       # how much one pitch stands out (a beep: high)
                if floor is None:                              # first 2 s: learn the room noise
                    warm.append(rms)
                    pre.append(x.copy())
                    if len(warm) >= 40:
                        floor = max(statistics.median(warm), 1.0)
                    continue
                loud = rms > floor * a.loud_x and rms > a.min_level
                if loud:
                    if cur is None:
                        if clip_buf is not None:               # a new sound before the last clip was finished
                            save_clip(os.path.join(s.dir, "clips", clip_buf[0]), rate, np.concatenate(clip_buf[1]))
                            clip_buf = None
                        cur = {"t0": t - 0.05, "pitches": [], "tones": [], "peak": 0.0, "pcm": list(pre)}
                    cur["pitches"].append(pitch)
                    cur["tones"].append(tone)
                    cur["peak"] = max(cur["peak"], rms)
                    quiet = 0
                elif cur is not None:
                    quiet += 1
                if cur is not None:
                    cur["pcm"].append(x.copy())
                    if quiet >= 3 or t - cur["t0"] > 20:      # 150 ms of quiet (or 20 s long): the sound is over
                        dur = t - cur["t0"] - quiet * 0.05
                        p = cur["pitches"]
                        gap = "" if last_end is None else "%.2f" % (cur["t0"] - last_end)
                        last_end = cur["t0"]
                        clip = ""
                        if s.media_ok and a.audio != "off":
                            clip = "%s_%dHz.wav" % (time.strftime("%Y%m%d-%H%M%S", time.localtime(cur["t0"])),
                                                    int(statistics.median(p)))
                            post, clip_buf = int(2 / 0.05), (clip, cur["pcm"])   # 2 s more, then write
                        s.row("sounds.csv", head, [now_iso(cur["t0"]), "%.3f" % cur["t0"], "%.2f" % dur,
                                                   int(statistics.median(p)), int(p[0]), int(p[-1]), int(min(p)),
                                                   int(max(p)), "%.1f" % statistics.median(cur["tones"]),
                                                   int(cur["peak"]), int(floor), "%.1f" % (cur["peak"] / floor), gap, clip])
                        s.counts["sounds"] += 1
                        m_n += 1
                        s.status.update(last_sound="%s %d Hz %.2fs" % (time.strftime("%H:%M:%S"),
                                                                       int(statistics.median(p)), dur))
                        if a.verbose_sounds:
                            s.event("sound", "%.2f s, %d Hz, %.0fx noise" % (dur, int(statistics.median(p)),
                                                                          cur["peak"] / floor))
                        cur = None
                if clip_buf is not None and cur is None:
                    clip_buf[1].append(x.copy())
                    post -= 1
                    if post <= 0:
                        try:
                            save_clip(os.path.join(s.dir, "clips", clip_buf[0]), rate, np.concatenate(clip_buf[1]))
                        except Exception as e:
                            s.event("error", "clip failed: %s" % e)
                        clip_buf = None
                if not loud:                                   # the room noise follows slowly between sounds,
                    floor = 0.98 * floor + 0.02 * max(rms, 1.0)
                else:                                          # and very slowly during them (never stuck)
                    floor = 0.999 * floor + 0.001 * rms
                pre.append(x.copy())
                m_loud = max(m_loud, rms)
                if int(t // 60) != minute:
                    s.row("audio_level.csv", lhead, [now_iso(minute * 60), int(floor), int(m_loud), m_n])
                    minute, m_loud, m_n = int(t // 60), 0.0, 0
                s.status["noise"] = floor
            backoff = 2
        except Exception as e:
            s.event("error", "microphone: %s" % e)
        finally:
            if pieces:
                pieces.close()
            if clip_buf is not None:                       # stopped during the 2 s after a sound: keep its clip
                try:
                    save_clip(os.path.join(s.dir, "clips", clip_buf[0]), rate, np.concatenate(clip_buf[1]))
                except Exception:
                    pass
            proc.kill()
            err = proc.stderr.read().decode(errors="replace")[-400:] if proc.stderr else ""
            proc.wait()
        if s.stop.is_set():
            break
        s.event("error", "microphone stopped, starting again in %d s. %s" % (backoff, err.strip() or "(no message)"))
        if "busy" in err.lower():
            s.event("error", "the microphone is used by another program. Use the shared device "
                             "(audio.device = mic_plug in aedmon_config.json) or stop the monitor")
        s.stop.wait(backoff)
        backoff = min(backoff * 2, 60)


# --------------------------------------------------------------------------
# Door switch and call button (pinctrl, like the monitor), temperature sensor, the Pi itself
# --------------------------------------------------------------------------
def read_pin(gpio):
    out = run_text(["pinctrl", "get", str(gpio)], timeout=3)
    m = re.search(r"\|\s*(hi|lo)\b", out)
    return m.group(1) if m else None


def gpio_thread(s, door, button):
    for g in [p for p in (door, button) if p]:
        run_text(["pinctrl", "set", str(g), "ip", "pu"])
    invert = bool((s.cfg.get("door") or {}).get("invert"))
    state = {"door": None, "button": None}
    seen = {"door": [], "button": []}
    pressed_at = None
    errors = 0
    while not s.stop.is_set():
        for name, g in (("door", door), ("button", button)):
            if not g:
                continue
            lvl = read_pin(g)
            if lvl is None:
                errors += 1
                if errors == 10:
                    s.event("error", "pinctrl does not answer for GPIO%d" % g)
                continue
            if name == "door":
                val = "closed" if (lvl == "lo") != invert else "open"
            else:
                val = "pressed" if lvl == "lo" else "released"
            seen[name] = (seen[name] + [val])[-2:]
            if len(seen[name]) == 2 and seen[name][0] == seen[name][1] and state[name] != val:
                first = state[name] is None
                state[name] = val
                s.status[name] = val
                if name == "door":
                    s.event("door", ("is %s (at start)" if first else "%s") % val, photo=0 if first else 3)
                elif val == "pressed":
                    pressed_at = time.time()
                    if not first:
                        s.event("button", "pressed", photo=1)
                elif pressed_at:
                    s.event("button", "released after %.1f s" % (time.time() - pressed_at))
                    pressed_at = None
        s.stop.wait(0.2)


def climate_thread(s):
    c = s.cfg.get("climate") or {}
    kind = c.get("sensor", "sht4x")
    if kind == "dht22":
        sensor = climate.DHT22Sensor(c.get("gpio", 22), 0, c.get("temp_offset", 0.0), c.get("hum_offset", 0.0))
    else:
        sensor = climate.I2CSensor(kind, c.get("bus", 1), c.get("address", 0x44),
                                   c.get("temp_offset", 0.0), c.get("hum_offset", 0.0))
    s.event("climate", "start %s, every %d s" % (kind, s.args.climate_every))
    fails = 0
    while not s.stop.is_set():
        try:
            t, h = sensor.read()
            dp = climate.dew_point(t, h)
            s.row("climate.csv", ["time", "temp_c", "humidity", "dew_point_c"],
                  [now_iso(), t, h, "" if dp is None else "%.1f" % dp])
            s.status.update(temp=t, hum=h)
            fails = 0
        except climate.ClimateError as e:
            fails += 1
            if fails in (3, 30):
                s.event("error", "temperature sensor: %s" % e)
        s.stop.wait(max(5, s.args.climate_every))


def system_thread(s):
    head = ["time", "cpu_temp_c", "throttled", "load1", "mem_free_mb", "disk_free_mb", "wifi_dbm"]
    while not s.stop.is_set():
        temp = read_file("/sys/class/thermal/thermal_zone0/temp")
        thr = run_text(["vcgencmd", "get_throttled"]).replace("throttled=", "")
        load = read_file("/proc/loadavg").split()[:1]
        mem = re.search(r"MemAvailable:\s+(\d+)", read_file("/proc/meminfo"))
        wifi = re.search(r"wlan0:\s+\S+\s+\S+\s+(-?\d+)", read_file("/proc/net/wireless"))
        disk = free_mb(s.dir)
        s.row("system.csv", head, ["%s" % now_iso(), "%.1f" % (int(temp) / 1000) if temp else "", thr,
                                   load[0] if load else "", int(mem.group(1)) // 1024 if mem else "", int(disk),
                                   wifi.group(1) if wifi else ""])
        if disk < MIN_FREE_MB and s.media_ok:
            s.media_ok = False
            s.event("disk", "only %d MB free: photos and sound files stop, numbers continue" % disk)
        elif disk > MIN_FREE_MB * 2 and not s.media_ok:
            s.media_ok = True
            s.event("disk", "%d MB free again: photos and sound files continue" % disk)
        s.stop.wait(60)


def notes_thread(s):
    """Notes from the keyboard (when run in a terminal) and from  zollcap.py --note  (the inbox file)."""
    def handle(line):
        line = line.strip()
        if not line:
            return
        if line.lower() in STOP_WORDS:
            s.event("note", "stop requested")
            s.stop.set()
        else:
            s.event("note", line, photo=s.args.burst)

    def keyboard():
        for line in sys.stdin:
            handle(line)
            if s.stop.is_set():
                return

    if sys.stdin and sys.stdin.isatty():
        threading.Thread(target=keyboard, daemon=True).start()
    pos = os.path.getsize(INBOX) if os.path.exists(INBOX) else 0
    while not s.stop.is_set():
        try:
            if os.path.exists(INBOX) and os.path.getsize(INBOX) > pos:
                with open(INBOX) as f:
                    f.seek(pos)
                    data = f.read()
                    pos = f.tell()
                for line in data.splitlines():
                    handle(line)
        except OSError:
            pass
        s.stop.wait(1)


# --------------------------------------------------------------------------
# Report: what the camera saw and what the microphone heard
# --------------------------------------------------------------------------
def read_csv(folder, name):
    path = os.path.join(folder, name)
    if not os.path.exists(path):
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def fnum(v, default=None):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def fmt_dur(sec):
    sec = int(sec)
    if sec < 120:
        return "%d s" % sec
    if sec < 7200:
        return "%d min" % (sec // 60)
    return "%.1f h" % (sec / 3600)


def make_report(folder):
    out = []
    p = out.append
    meta = {}
    try:
        with open(os.path.join(folder, "session.json")) as f:
            meta = json.load(f)
    except (OSError, ValueError):
        pass
    p("ZOLL AED Plus capture report  (zollcap %s)" % VERSION)
    p("Folder:   %s" % folder)
    p("Label:    %s" % meta.get("label", "?"))
    p("Pi:       %s  %s" % (meta.get("host", "?"), meta.get("pi_model", "")))
    p("Started:  %s   ended: %s" % (meta.get("started", "?"), meta.get("ended", "(still running or stopped hard)")))
    if meta.get("duration_s"):
        p("Length:   %s" % fmt_dur(meta["duration_s"]))
    p("")

    ev = read_csv(folder, "events.csv")
    notes = [e for e in ev if e["kind"] in ("note", "door", "button", "disk", "window")]
    if notes:
        p("Timeline (notes, window colour, door, button)")
        for e in notes[:200]:
            p("  %s  %-7s %s" % (e["time"][11:19], e["kind"], e["detail"]))
        p("")

    cam = read_csv(folder, "camera.csv")
    p("Camera")
    if not cam:
        p("  no camera data")
    else:
        fps = [fnum(r["frames"], 0) for r in cam]
        p("  %d seconds recorded, %.1f frames a second on average" % (len(cam), statistics.mean(fps)))
        has_box = any(fnum(r["box_r"], 0) for r in cam)
        if not has_box:
            p("  no box around the status window was set: only whole-picture numbers. Set it with --roi or in the")
            p("  monitor (Adjust box) so the next capture measures the window itself.")
        else:
            # colour per second of the box: green, red, both or neither (shares above 2 % of the box)
            def colour(r):
                return box_colour(fnum(r["box_red_share"], 0), fnum(r["box_green_share"], 0))
            segs = []
            for r in cam:
                col, t = colour(r), fnum(r["epoch"], 0)
                if segs and segs[-1][0] == col and t - segs[-1][2] <= 5:
                    segs[-1][2] = t
                else:
                    segs.append([col, t, t])
            tot = collections.Counter()
            for col, a_, b_ in segs:
                tot[col] += b_ - a_ + 1
            p("  Colour seen in the box (share of time): " + ", ".join(
                "%s %.0f %%" % (k, 100 * v / max(1, sum(tot.values()))) for k, v in tot.most_common()))
            p("  Colour periods (a change after the first means the window changed):")
            for col, a_, b_ in segs[:60]:
                p("    %s - %s  %-10s %s" % (time.strftime("%H:%M:%S", time.localtime(a_)),
                                             time.strftime("%H:%M:%S", time.localtime(b_)), col, fmt_dur(b_ - a_ + 1)))
            if len(segs) > 60:
                p("    ... %d more" % (len(segs) - 60))
            swings = [fnum(r["box_y_max"], 0) - fnum(r["box_y_min"], 0) for r in cam]
            big = sum(1 for x in swings if x > 25)
            p("  Brightness of the box: %.0f..%.0f (mean %.0f). Seconds with a swing over 25 inside the second: %d of %d"
              % (min(fnum(r["box_y_min"], 0) for r in cam), max(fnum(r["box_y_max"], 0) for r in cam),
                 statistics.mean(fnum(r["box_y_mean"], 0) for r in cam), big, len(cam)))
            p("  (a flashing indicator gives many such seconds at a steady rhythm; a static window gives almost none)")
        frames = read_csv(folder, "frames.csv")
        if frames and has_box:
            ys = [fnum(r["box_y_mean"], 0) for r in frames]
            ts = [fnum(r["epoch"], 0) for r in frames]
            med = statistics.median(ys)
            peaks = [ts[i] for i in range(1, len(ys) - 1) if ys[i] - med > 25 and ys[i] >= ys[i - 1] and ys[i] > ys[i + 1]]
            if len(peaks) >= 3:
                gaps = [b - a for a, b in zip(peaks, peaks[1:]) if b - a > 0.3]
                if gaps:
                    p("  Bright moments in the box (every frame): %d, median gap %.2f s" % (len(peaks), statistics.median(gaps)))
            else:
                p("  Bright moments in the box (every frame): none, so no flashing was seen")
    p("")

    snd = read_csv(folder, "sounds.csv")
    p("Microphone")
    if not snd:
        lv = read_csv(folder, "audio_level.csv")
        p("  no sounds above the room noise" + (" (room noise about %s)" % lv[-1]["noise"] if lv else ""))
    else:
        dur = meta.get("duration_s") or 1
        p("  %d sounds (%.1f an hour)" % (len(snd), len(snd) * 3600 / max(dur, 1)))
        groups = collections.defaultdict(list)
        for r in snd:
            groups[int(round(fnum(r["pitch_hz"], 0) / 100.0)) * 100].append(r)
        p("  By pitch (100 Hz groups), most common first:")
        p("    pitch     count  length (median)  tone (median)  loudness x noise  start->end Hz (median)")
        for hz, rows in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:12]:
            p("    %5d Hz  %5d  %6.2f s          %6.1f         %6.1f            %d -> %d" % (
                hz, len(rows), statistics.median(fnum(r["seconds"], 0) for r in rows),
                statistics.median(fnum(r["tone"], 0) for r in rows),
                statistics.median(fnum(r["x_noise"], 0) for r in rows),
                statistics.median(fnum(r["pitch_start_hz"], 0) for r in rows),
                statistics.median(fnum(r["pitch_end_hz"], 0) for r in rows)))
        # beeps = short, clearly tonal sounds; look at their rhythm (the ZOLL low-battery beep: once a minute)
        beeps = [r for r in snd if fnum(r["seconds"], 9) <= 1.5 and fnum(r["tone"], 0) >= 8]
        p("  Beep-like sounds (at most 1.5 s, one clear pitch): %d" % len(beeps))
        if len(beeps) >= 3:
            bt = [fnum(r["epoch"], 0) for r in beeps]
            gaps = [b - a for a, b in zip(bt, bt[1:])]
            near60 = sum(1 for g in gaps if 50 <= g <= 70)
            p("    gaps between them: median %.1f s, shortest %.1f s, longest %.1f s; %d of %d gaps are 50 to 70 s"
              % (statistics.median(gaps), min(gaps), max(gaps), near60, len(gaps)))
            p("    pitch median %d Hz, length median %.2f s" % (statistics.median(fnum(r["pitch_hz"], 0) for r in beeps),
                                                                statistics.median(fnum(r["seconds"], 0) for r in beeps)))
        p("  First sounds:")
        for r in snd[:25]:
            p("    %s  %5.2f s  %5s Hz (%s->%s)  tone %5s  %5sx noise  gap %s" % (
                r["time"][11:19], fnum(r["seconds"], 0), r["pitch_hz"], r["pitch_start_hz"], r["pitch_end_hz"],
                r["tone"], r["x_noise"], r["gap_s"] or "-"))
    p("")

    cl = read_csv(folder, "climate.csv")
    if cl:
        ts_, hs_ = [fnum(r["temp_c"]) for r in cl], [fnum(r["humidity"]) for r in cl]
        p("Cabinet climate: %.1f..%.1f C (mean %.1f), humidity %.0f..%.0f %%, %d readings"
          % (min(ts_), max(ts_), statistics.mean(ts_), min(hs_), max(hs_), len(cl)))
    sy = read_csv(folder, "system.csv")
    if sy:
        temps = [fnum(r["cpu_temp_c"]) for r in sy if fnum(r["cpu_temp_c"]) is not None]
        thr = sorted({r["throttled"] for r in sy if r["throttled"] not in ("", "0x0")})
        p("Pi: CPU %.0f..%.0f C, lowest free disk %s MB%s" % (
            min(temps) if temps else 0, max(temps) if temps else 0, min(int(fnum(r["disk_free_mb"], 0)) for r in sy),
            (", power/heat flags " + " ".join(thr)) if thr else ", no power or heat problems"))
    errs = [e for e in ev if e["kind"] == "error"]
    if errs:
        p("Errors: %d (first: %s %s)" % (len(errs), errs[0]["time"][11:19], errs[0]["detail"][:150]))
    photos = len([n for n in os.listdir(os.path.join(folder, "photos"))]) if os.path.isdir(os.path.join(folder, "photos")) else 0
    clips = len(os.listdir(os.path.join(folder, "clips"))) if os.path.isdir(os.path.join(folder, "clips")) else 0
    p("Files: %d photos, %d sound clips. Copy the whole folder to a PC to look at it:" % (photos, clips))
    p("  scp -r %s@%s:%s ." % (os.environ.get("USER", "pi"), meta.get("host", "<pi>"), folder))
    return "\n".join(out)


# --------------------------------------------------------------------------
# Start, run, stop
# --------------------------------------------------------------------------
def parse_box(text):
    try:
        v = [float(x) for x in text.split(",")]
        assert len(v) == 4 and all(0 <= x <= 1 for x in v) and v[2] > 0 and v[3] > 0
        return v
    except (ValueError, AssertionError):
        raise argparse.ArgumentTypeError("--roi needs x,y,w,h as parts of the picture (0 to 1), e.g. 0.4,0.3,0.1,0.08")


def running_info():
    try:
        with open(RUNNING) as f:
            info = json.load(f)
        os.kill(info["pid"], 0)
        return info
    except (OSError, ValueError, KeyError):
        return None


def monitor_active():
    return run_text(["systemctl", "is-active", "aed-monitor"]) == "active"


def main():
    ap = argparse.ArgumentParser(description="ZOLL AED Plus data capture (camera, microphone, door, button, climate).",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n")[1])
    ap.add_argument("--label", default="capture", help="name of this test, e.g. ready, batteries-out, pads-unplugged")
    ap.add_argument("--minutes", type=float, help="how long (default 30 minutes)")
    ap.add_argument("--hours", type=float, help="how long, in hours (for long runs)")
    ap.add_argument("--note", help="add a note to the capture that is running now, then exit")
    ap.add_argument("--stop", action="store_true", help="stop the capture that is running now, then exit")
    ap.add_argument("--report", metavar="FOLDER", help="print (and save) the report of a capture folder, then exit")
    ap.add_argument("--list", action="store_true", help="list the captures on this Pi, then exit")
    ap.add_argument("--stop-monitor", action="store_true", help="stop aed-monitor during the capture, start it again after")
    ap.add_argument("--roi", type=parse_box, help="box around the status window, x,y,w,h as parts of the picture "
                                                    "(default: the monitor's box)")
    ap.add_argument("--width", type=int, default=1280, help="picture width (default 1280)")
    ap.add_argument("--height", type=int, default=960, help="picture height (default 960)")
    ap.add_argument("--fps", type=int, default=10, help="frames a second (default 10)")
    ap.add_argument("--ev", type=float, default=0.0, help="exposure correction (default 0; the monitor uses -1 for LEDs)")
    ap.add_argument("--photo-every", type=float, help="seconds between periodic photos (default 10, long runs 60, 0 = off)")
    ap.add_argument("--quality", type=int, default=85, help="JPEG quality (default 85)")
    ap.add_argument("--burst", type=int, default=6, help="photos taken after a note (one every 0.5 s, default 6)")
    ap.add_argument("--audio", choices=("full", "clips", "off"), help="full recording, clips around sounds only, or "
                                                                      "no sound files (default: full up to 3 h, clips after)")
    ap.add_argument("--mic", help="ALSA device (default: audio.device from aedmon_config.json)")
    ap.add_argument("--rate", type=int, default=16000, help="sample rate (default 16000: pitches up to 8 kHz)")
    ap.add_argument("--loud-x", type=float, default=2.5, help="a sound is this many times louder than the room (default 2.5)")
    ap.add_argument("--min-level", type=float, default=30, help="ignore sounds below this loudness (default 30)")
    ap.add_argument("--verbose-sounds", action="store_true", help="print every sound while capturing")
    ap.add_argument("--light-delta", type=float, default=25, help="box brightness change that is logged (default 25)")
    ap.add_argument("--scene-delta", type=float, default=18, help="whole picture change that is logged (default 18)")
    ap.add_argument("--climate-every", type=int, help="seconds between temperature readings (default: the monitor's)")
    ap.add_argument("--no-camera", action="store_true")
    ap.add_argument("--no-mic", action="store_true")
    ap.add_argument("--no-sensors", action="store_true", help="no door, button or temperature sensor")
    ap.add_argument("--fast-log", choices=("on", "off"), help="numbers for every frame (default: on up to 2 h)")
    a = ap.parse_args()
    os.makedirs(ROOT, exist_ok=True)

    if a.note or a.stop:
        info = running_info()
        if not info:
            sys.exit("No capture is running.")
        with open(INBOX, "a") as f:
            f.write(("stop" if a.stop else a.note.replace("\n", " ")) + "\n")
        print("Sent to the capture in %s" % info["dir"])
        return
    if a.report:
        folder = os.path.abspath(a.report)
        text = make_report(folder)
        with open(os.path.join(folder, "report.txt"), "w") as f:
            f.write(text + "\n")
        print(text)
        return
    if a.list:
        rows = sorted(d for d in os.listdir(ROOT) if os.path.isdir(os.path.join(ROOT, d)))
        for d in rows:
            path = os.path.join(ROOT, d)
            size = sum(os.path.getsize(os.path.join(r, n)) for r, _, ns in os.walk(path) for n in ns)
            print("%-45s %8.1f MB" % (d, size / 1e6))
        print("%d captures, %d MB free" % (len(rows), free_mb(ROOT)) if rows else "No captures yet.")
        return

    if running_info():
        sys.exit("A capture is already running (%s). Stop it first: python3 zollcap.py --stop" % running_info()["dir"])
    seconds = (a.hours * 3600 if a.hours else 0) + (a.minutes * 60 if a.minutes else 0) or 30 * 60
    long_run = seconds > 3 * 3600
    a.audio = a.audio or ("clips" if long_run else "full")
    a.photo_every = (60 if long_run else 10) if a.photo_every is None else a.photo_every
    a.fast_log = (a.fast_log or ("on" if seconds <= 2 * 3600 else "off")) == "on"
    cfg = load_config()
    a.climate_every = a.climate_every or int((cfg.get("climate") or {}).get("interval", 30))

    stopped_monitor = False
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("Note: run as your normal user, not with sudo: the shared microphone (mic_plug) is defined in your own "
              "~/.asoundrc and sudo cannot see it.")
    if monitor_active() and not a.no_camera:        # the microphone is shared (mic_plug); the camera is not
        if not a.stop_monitor:
            sys.exit("The AED monitor is running and holds the camera.\n"
                     "Add --stop-monitor (it is stopped now and started again when the capture ends),\n"
                     "or stop it yourself:  sudo systemctl stop aed-monitor\n"
                     "(--no-camera records sound and sensors while the monitor keeps running.)")
        print("Stopping aed-monitor for the capture ...")
        if subprocess.run(["sudo", "systemctl", "stop", "aed-monitor"]).returncode != 0:
            sys.exit("Could not stop aed-monitor.")
        stopped_monitor = True
        time.sleep(2)

    label = re.sub(r"[^A-Za-z0-9_-]+", "-", a.label).strip("-") or "capture"
    folder = os.path.join(ROOT, "%s_%s" % (time.strftime("%Y%m%d-%H%M%S"), label))
    s = Session(folder, a, cfg)
    door_cfg, call_cfg = cfg.get("door") or {}, cfg.get("call") or {}
    door = int(door_cfg.get("gpio", 17)) if door_cfg.get("enabled") and not a.no_sensors else 0
    button = int(call_cfg.get("gpio", 27)) if call_cfg.get("enabled") and not a.no_sensors else 0
    door = 0 if door in MIC_PINS else door
    button = 0 if button in MIC_PINS else button
    use_climate = bool((cfg.get("climate") or {}).get("enabled")) and not a.no_sensors
    meta = {"label": label, "zollcap": VERSION, "host": socket.gethostname(),
            "pi_model": read_file("/proc/device-tree/model").strip("\x00"),
            "git": run_text(["git", "-C", HERE, "log", "-1", "--format=%h %cd", "--date=short"]),
            "started": now_iso(), "planned_s": seconds,
            "settings": {k: v for k, v in vars(a).items() if k not in ("note", "stop", "report", "list")},
            "sensors": {"camera": not a.no_camera, "microphone": not a.no_mic, "door_gpio": door,
                        "button_gpio": button, "climate": (cfg.get("climate") or {}).get("sensor") if use_climate else None},
            "monitor_config": {k: cfg.get(k) for k in ("site", "camera", "detection", "door", "climate")},
            "audio_device": a.mic or (cfg.get("audio") or {}).get("device")}
    if isinstance(meta["monitor_config"].get("site"), dict):
        meta["monitor_config"]["site"] = {k: v for k, v in meta["monitor_config"]["site"].items() if k != "contact"}

    def save_meta():
        with open(os.path.join(folder, "session.json"), "w") as f:
            json.dump(meta, f, indent=2)
    save_meta()
    with open(RUNNING, "w") as f:
        json.dump({"pid": os.getpid(), "dir": folder}, f)

    def on_signal(sig, frm):
        s.stop.set()
    signal.signal(signal.SIGTERM, on_signal)
    if hasattr(signal, "SIGHUP"):                 # closing the SSH window ends the capture cleanly
        signal.signal(signal.SIGHUP, on_signal)

    s.event("start", "%s for %s. Camera %s, microphone %s, door GPIO%s, button GPIO%s, climate %s" % (
        label, fmt_dur(seconds), "on" if not a.no_camera else "off", "on (%s)" % a.audio if not a.no_mic else "off",
        door or "-", button or "-", meta["sensors"]["climate"] or "-"))
    threads = [threading.Thread(target=system_thread, args=(s,), daemon=True),
               threading.Thread(target=notes_thread, args=(s,), daemon=True)]
    if not a.no_camera:
        threads.append(threading.Thread(target=camera_thread, args=(s,), daemon=True))
    if not a.no_mic:
        threads.append(threading.Thread(target=audio_thread, args=(s,), daemon=True))
    if door or button:
        threads.append(threading.Thread(target=gpio_thread, args=(s, door, button), daemon=True))
    if use_climate:
        threads.append(threading.Thread(target=climate_thread, args=(s,), daemon=True))
    for t in threads:
        t.start()

    print("Capturing into %s" % folder)
    print("Type a note + Enter to mark a moment (or from another window: python3 zollcap.py --note \"...\"). "
          "Type  stop  or press Ctrl+C to end.")
    end = time.time() + seconds
    tty = sys.stdout.isatty()
    try:
        while not s.stop.is_set() and time.time() < end:
            s.stop.wait(2)
            if tty:
                st = s.status
                line = "%s left | %d frames %s fps | window %s, box %s r%.2f g%.2f | sounds %d %s | door %s | %s" % (
                    fmt_dur(end - time.time()), s.counts["frames"], st.get("fps", "-"), st.get("window", "-"),
                    "%.0f" % st["box"] if "box" in st else "-", st.get("red", 0), st.get("green", 0),
                    s.counts["sounds"], st.get("last_sound", ""), st.get("door", "-"),
                    "%.1f C %.0f %%" % (st["temp"], st["hum"]) if "temp" in st else "")
                print("\r" + line[:150].ljust(150), end="", flush=True)
    except KeyboardInterrupt:
        pass
    print()
    s.stop.set()
    s.event("end", "after %s" % fmt_dur(time.time() - s.started))
    time.sleep(1.5)                     # let the threads finish their last rows and files
    meta.update(ended=now_iso(), duration_s=round(time.time() - s.started, 1))
    save_meta()
    s.close()
    try:
        os.remove(RUNNING)
    except OSError:
        pass
    if stopped_monitor:
        print("Starting aed-monitor again ...")
        subprocess.run(["sudo", "systemctl", "start", "aed-monitor"])
    text = make_report(folder)
    with open(os.path.join(folder, "report.txt"), "w") as f:
        f.write(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
