#!/usr/bin/env python3
"""
Beep calibration for the AED monitor: measures what the AED's beep really sounds like, when it
beeps, and computes the detector settings from it.

    sudo systemctl stop aed-monitor           # the microphone can only be used by one program
    python3 beepcal.py                        # listen for 3 minutes
    python3 beepcal.py 120                    # listen for 2 hours (type  stop  + Enter to stop earlier)
    python3 beepcal.py --file day.wav         # analyse an existing recording (WAV or .raw) instead
    python3 beepcal.py --write                # also save the settings into aedmon_config.json
    sudo systemctl start aed-monitor          # then restart the monitor to use them

While it listens, type  stop  and press Enter (or press Ctrl+C): it stops there and reports
everything heard up to that moment. The sound is written to a file in data/ and analysed in
pieces, so long recordings (hours) are fine; the file is deleted afterwards (use --keep to keep it).

What it reports: the beep (pitch at the start and end of a rising chirp, length, loudness above
the noise, interval), a timeline of the beeping bursts and the quiet periods between them, and
proposed audio settings with the false beeps per hour they would give. The list of events is
saved as a CSV file in data/. Needs python3-numpy and alsa-utils.
"""
import argparse
import csv
import json
import os
import signal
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

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "aedmon_config.json")
WIN = 0.05                      # seconds per analysis window
CHUNK = 2400                    # windows per piece (2 minutes) = low memory
MONITOR_MAX_HZ = 3900           # the monitor listens at 8 kHz and can use pitches up to this
MAX_EVENTS = 4000
STOP_WORDS = ("stop", "s", "q", "quit", "exit", "dtop")


class Pcm:
    """16-bit mono samples read in pieces from a .raw file or a WAV file."""

    def __init__(self, path, rate):
        self.path, self.rate, self.wav = path, rate, None
        if path.lower().endswith(".wav"):
            self.wav = wave.open(path, "rb")
            if self.wav.getsampwidth() != 2:
                sys.exit("Only 16-bit WAV files are supported.")
            self.ch, self.rate = self.wav.getnchannels(), self.wav.getframerate()
            self.n = self.wav.getnframes()
        else:
            self.ch = 1
            self.n = os.path.getsize(path) // 2
            self.mm = np.memmap(path, dtype="<i2", mode="r") if self.n else None

    def get(self, start, count):
        count = max(0, min(count, self.n - start))
        if self.wav:
            self.wav.setpos(start)
            a = np.frombuffer(self.wav.readframes(count), dtype="<i2")
            return (a[::self.ch] if self.ch > 1 else a).astype(np.float64)
        return np.asarray(self.mm[start:start + count], dtype=np.float64)

    def close(self):
        if self.wav:
            self.wav.close()
        elif self.n:
            del self.mm


def record(device, rate, seconds, path):
    """Record to a raw file until the time is up, the user types stop, or Ctrl+C."""
    cmd = ["arecord", "-q", "-D", device, "-f", "S16_LE", "-r", str(rate), "-c", "1", "-t", "raw"]
    stop = threading.Event()

    def reader():
        try:
            for line in sys.stdin:
                if line.strip().lower() in STOP_WORDS:
                    stop.set()
                    return
        except (OSError, ValueError):
            pass
    threading.Thread(target=reader, daemon=True).start()
    try:
        out = open(path, "wb")
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.PIPE)
    except FileNotFoundError:
        sys.exit("arecord is missing: sudo apt install -y alsa-utils")
    t0, last = time.time(), 0
    print("Listening for up to %s. Type  stop  and press Enter to stop earlier (or Ctrl+C)." % hms(seconds))
    print("Keep the AED beeping next to the microphone.")
    try:
        while not stop.is_set() and time.time() - t0 < seconds:
            if proc.poll() is not None:
                err = proc.stderr.read().decode(errors="replace").strip()[:200]
                if time.time() - t0 < 5:
                    sys.exit("Could not record from '%s': %s" % (device, err))
                print("The microphone stopped (%s). Using what was recorded." % err)
                break
            time.sleep(0.5)
            if time.time() - last >= 60:
                last = time.time()
                print("  %s recorded, %s left (type stop to finish now)" % (
                    hms(time.time() - t0), hms(max(0, seconds - (time.time() - t0)))), flush=True)
    except KeyboardInterrupt:
        print("\nStopping ...")
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
    out.close()
    return t0


def hms(sec):
    sec = int(sec)
    return "%d:%02d:%02d" % (sec // 3600, sec % 3600 // 60, sec % 60) if sec >= 3600 else "%d:%02d" % (sec // 60, sec % 60)


def analyse(pcm, lo=800, hi=None):
    """Return (floor_rms, events). An event is a run of windows with a narrow, loud tone."""
    rate = pcm.rate
    n = int(rate * WIN)
    hi = hi or min(rate // 2 - 100, 7500)
    nwin = pcm.n // n
    if nwin < 40:
        sys.exit("Too little sound to analyse (need at least a few seconds).")
    hann = np.hanning(n)
    k0, k1 = int(lo * n / rate), int(hi * n / rate) + 1
    rms = np.zeros(nwin)
    for c in range(0, nwin, CHUNK):                       # pass 1: loudness of every window
        m = min(CHUNK, nwin - c)
        w = pcm.get(c * n, m * n).reshape(m, n)
        w = w - w.mean(axis=1, keepdims=True)
        rms[c:c + m] = np.sqrt((w * w).mean(axis=1))
    floor = float(np.median(rms))
    cand, ratio, pk = np.zeros(nwin, bool), np.zeros(nwin), np.zeros(nwin)
    bg = None
    for c in range(0, nwin, CHUNK):                       # pass 2: narrow tones against the learned noise
        m = min(CHUNK, nwin - c)
        w = pcm.get(c * n, m * n).reshape(m, n)
        w = w - w.mean(axis=1, keepdims=True)
        band = (np.abs(np.fft.rfft(w * hann, axis=1)) ** 2)[:, k0:k1]
        if bg is None:      # the usual noise: median of the whole first piece (a silent start cannot spoil it)
            bg = np.median(band, axis=0)
            bg = np.maximum(bg, 1e-3 * float(band.mean()) + 1e-9)
        for i in range(m):
            k = int(np.argmax(band[i]))
            a0, a1 = max(k - 2, 0), k + 3
            g = c + i
            ratio[g] = band[i, a0:a1].sum() / (bg[a0:a1].sum() + 1e-9)
            pk[g] = (k0 + k) * rate / n
            cand[g] = ratio[g] >= 5 and rms[g] >= 1.5 * floor
            if not cand[g]:
                bg = np.maximum(0.97 * bg + 0.03 * band[i], 1e-3 * float(bg.mean()))
    events, i = [], 0
    while i < nwin:
        if not cand[i]:
            i += 1
            continue
        j = i
        while j + 1 < nwin and (cand[j + 1] or (j + 2 < nwin and cand[j + 2])):
            j += 1
        idx = [m for m in range(i, j + 1) if cand[m]]
        best = max(idx, key=lambda m: ratio[m])
        seg = pcm.get(best * n, n)
        seg = seg - seg.mean()
        pad = np.abs(np.fft.rfft(seg * hann, 8 * n)) ** 2
        f = np.arange(len(pad)) * rate / (8 * n)
        mk = (f >= lo) & (f <= hi)
        events.append({"t": i * WIN, "dur": (idx[-1] - idx[0] + 1) * WIN, "f_first": float(pk[idx[0]]),
                       "f_last": float(pk[idx[-1]]), "f_peak": float(f[mk][int(np.argmax(pad[mk]))]),
                       "rms": float(rms[best]), "loud": float(rms[best] / floor) if floor else 0.0,
                       "ratio": float(ratio[best])})
        i = j + 1
    return floor, events


def find_period(events):
    """The beep is the set of events that repeat at a regular interval. Returns (period, members)."""
    if len(events) < 4:
        return None, []
    t = np.array([e["t"] for e in events])
    diffs = []
    for a in range(len(t)):
        hi = np.searchsorted(t, t[a] + 150)
        d = t[a + 1:hi] - t[a]
        diffs.append(d[d >= 0.5])
    diffs = np.concatenate(diffs) if diffs else np.array([])
    if not len(diffs):
        return None, []
    hist, edges = np.histogram(diffs, bins=np.arange(0.5, 150.2, 0.2))
    b = int(np.argmax(hist))
    p0 = (edges[b] + edges[b + 1]) / 2
    near = diffs[np.abs(diffs - p0) <= 0.3]
    period = float(np.median(near)) if len(near) else float(p0)
    best_mask, best_n = None, 0
    for e in events:
        dt = (t - e["t"]) / period
        mask = np.abs(dt - np.round(dt)) * period <= 0.3
        if mask.sum() > best_n:
            best_mask, best_n = mask, int(mask.sum())
    return period, [events[i] for i in np.nonzero(best_mask)[0]]


def pct(v, p):
    return float(np.percentile(v, p))


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def passes(e, s):
    rise = e["f_last"] - e["f_first"]
    return (e["ratio"] >= s["snr"] and e["loud"] >= s["loud_x"] and e["dur"] <= s["max_len"]
            and (not s["sweep"] or rise >= s["sweep"]) and s["freq_min"] <= e["f_peak"] <= s["freq_max"])


def propose(mem):
    """Detector settings that accept every beep in mem (the AED's beeps) with some margin."""
    ff, fl, fp = [e["f_first"] for e in mem], [e["f_last"] for e in mem], [e["f_peak"] for e in mem]
    dur, rise = [e["dur"] for e in mem], [e["f_last"] - e["f_first"] for e in mem]
    loud, ratio = [e["loud"] for e in mem], [e["ratio"] for e in mem]
    lowest, highest = min(ff + fl + fp), max(ff + fl + fp)
    s = {"freq_min": int(clamp(round((lowest - 300) / 50) * 50, 200, 3800)),
         "freq_max": int(clamp(round((highest + 300) / 50) * 50, 400, MONITOR_MAX_HZ)),
         "snr": round(clamp(0.8 * pct(ratio, 10), 3, 30), 1),
         "loud_x": round(clamp(0.7 * pct(loud, 10), 1.5, 20), 1),
         "sweep": int(round(clamp(0.5 * pct(rise, 10), 200, 1500) / 50) * 50) if statistics.median(rise) >= 400 else 0,
         "max_len": round(clamp(1.5 * max(dur), 0.3, 3.0), 1)}
    s["freq_max"] = max(s["freq_max"], s["freq_min"] + 200)
    return s


def clock(t, start):
    return time.strftime("%H:%M:%S", time.localtime(start + t)) if start else hms(t)


def main():
    ap = argparse.ArgumentParser(description="Calibrate the beep detector on the real AED beep")
    ap.add_argument("minutes", nargs="?", type=float, default=3, help="minutes to listen (default 3)")
    ap.add_argument("--device", default="plughw:1,0")
    ap.add_argument("--rate", type=int, default=0, help="sample rate (default 16000, or 8000 above 20 minutes)")
    ap.add_argument("--file", help="analyse a recording (.wav or .raw) instead of listening")
    ap.add_argument("--keep", action="store_true", help="keep the recorded sound file")
    ap.add_argument("--write", action="store_true", help="save the settings into aedmon_config.json")
    a = ap.parse_args()

    os.makedirs(os.path.join(HERE, "data"), exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    start, temp = None, None
    if a.file:
        pcm = Pcm(a.file, a.rate or 8000)
        start = os.path.getmtime(a.file) - pcm.n / pcm.rate
    else:
        try:
            busy = subprocess.run(["systemctl", "is-active", "--quiet", "aed-monitor"]).returncode == 0
        except FileNotFoundError:
            busy = False
        if busy:
            sys.exit("The monitor is using the microphone. Stop it first:\n  sudo systemctl stop aed-monitor\n"
                     "and start it again afterwards:\n  sudo systemctl start aed-monitor")
        rate = a.rate or (8000 if a.minutes > 20 else 16000)
        temp = os.path.join(HERE, "data", "beepcal_%s.raw" % stamp)
        start = record(a.device, rate, a.minutes * 60, temp)
        pcm = Pcm(temp, rate)
    total = pcm.n / pcm.rate
    print("\nAnalysing %s of sound (this takes a while for long recordings) ..." % hms(total), flush=True)
    floor, events = analyse(pcm)
    pcm.close()
    if temp and not a.keep:
        os.remove(temp)
    elif temp:
        print("Sound file kept: %s" % temp)
    print("Recording: %s at %d Hz.  Noise level (rms): %d.  Loud tone events found: %d" % (
        hms(total), pcm.rate, floor, len(events)))
    if len(events) > MAX_EVENTS:
        events = sorted(sorted(events, key=lambda e: -e["ratio"])[:MAX_EVENTS], key=lambda e: e["t"])
        print("(too many events: only the %d strongest are used)" % MAX_EVENTS)

    path = os.path.join(HERE, "data", "beepcal_%s.csv" % stamp)
    with open(path, "w", newline="") as f:
        wr = csv.writer(f)
        wr.writerow(["clock_time", "second", "length_s", "pitch_start_hz", "pitch_end_hz", "pitch_peak_hz",
                     "loudness_rms", "times_noise", "strength"])
        for e in events:
            wr.writerow([clock(e["t"], start), round(e["t"], 2), round(e["dur"], 2), round(e["f_first"]),
                         round(e["f_last"]), round(e["f_peak"]), round(e["rms"]), round(e["loud"], 1),
                         round(e["ratio"], 1)])
    print("Event list saved: %s" % path)

    period, mem = find_period(events)
    cover = len(mem) / max(1, total / period) if period else 0
    if not period or len(mem) < 4:
        print("\nNo regular beep found.")
        print("Check: was the AED beeping during the recording (it beeps in bursts, then is silent for about 30 minutes)?")
        print("Is the microphone a few centimetres from the AED beeper? Is the gain about 25% "
              "(amixer -c 1 sset 'Mic' 25%)? Then run this again, or listen longer.")
        for e in events[:8]:
            print("  at %s  %.2f s  %4d -> %4d Hz  %5.1fx noise  strength %.1f" % (
                clock(e["t"], start), e["dur"], e["f_first"], e["f_last"], e["loud"], e["ratio"]))
        return
    ff, fl = [e["f_first"] for e in mem], [e["f_last"] for e in mem]
    fp, dur = [e["f_peak"] for e in mem], [e["dur"] for e in mem]
    rise = [e["f_last"] - e["f_first"] for e in mem]
    loud, ratio = [e["loud"] for e in mem], [e["ratio"] for e in mem]
    gaps = [b["t"] - a_["t"] for a_, b in zip(mem, mem[1:])]
    short = [g for g in gaps if g < 3 * period]
    print("\nTHE AED BEEP (%d beeps on the main beat):" % len(mem))
    print("  most common interval  %.1f s   (typical gaps %.1f to %.1f s)" % (
        period, min(short or gaps), max(short or gaps)))
    print("  length                %.2f s   (up to %.2f s)" % (statistics.median(dur), max(dur)))
    print("  pitch                 %d Hz at the start -> %d Hz at the end   (loudest part %d Hz)" % (
        statistics.median(ff), statistics.median(fl), statistics.median(fp)))
    print("  loudness              %.1fx the noise (weakest %.1fx)" % (statistics.median(loud), min(loud)))
    print("  tone strength         %.1f (weakest %.1f)" % (statistics.median(ratio), min(ratio)))

    # all beeps that look like this beep (also when the interval is different), grouped into bursts
    plo, phi, md, ml = pct(fp, 2) - 250, pct(fp, 98) + 250, max(dur), min(loud)
    beeps = [e for e in events if plo <= e["f_peak"] <= phi and e["dur"] <= 1.5 * md and e["loud"] >= 0.7 * ml]
    beep_ids = {id(e) for e in beeps}
    others = [e for e in events if id(e) not in beep_ids]
    bursts, cur = [], []
    for e in beeps:
        if cur and e["t"] - cur[-1]["t"] > max(15, 3 * period):
            bursts.append(cur)
            cur = []
        cur.append(e)
    if cur:
        bursts.append(cur)
    bursts = [b for b in bursts if len(b) >= 2]
    print("\nTIMELINE: %d beeps that look like the AED beep, in %d burst(s):" % (len(beeps), len(bursts)))
    prev_end = 0
    for b in bursts[:40]:
        g = [y["t"] - x["t"] for x, y in zip(b, b[1:])]
        print("  %s -> %s   %3d beeps   every %.1f s   (quiet before it: %s)" % (
            clock(b[0]["t"], start), clock(b[-1]["t"], start), len(b), statistics.median(g),
            hms(b[0]["t"] - prev_end)))
        prev_end = b[-1]["t"]
    if len(bursts) > 40:
        print("  ... %d more bursts (see the CSV)" % (len(bursts) - 40))
    if len(bursts) >= 2:
        starts = [b[0]["t"] for b in bursts]
        sg = [y - x for x, y in zip(starts, starts[1:])]
        print("  bursts start about every %s (from %s to %s)" % (hms(statistics.median(sg)), hms(min(sg)), hms(max(sg))))
    print("  other loud sounds not like the beep: %d" % len(others))

    highest = max(ff + fl + fp)
    s = propose(mem)
    false = sum(1 for e in others if passes(e, s))
    print("\nPROPOSED SETTINGS (audio):")
    for k in ("freq_min", "freq_max", "snr", "sweep", "loud_x", "max_len"):
        print("  %-9s %s" % (k, s[k]))
    print("  expected false beeps with these settings: about %.1f per hour (%d in this recording)" % (
        false * 3600.0 / total, false))
    miss = sum(1 for e in beeps if not passes(e, s))
    print("  AED beeps these settings would miss in this recording: %d of %d" % (miss, len(beeps)))
    if highest > MONITOR_MAX_HZ - 100:
        print("  WARNING: the beep reaches %d Hz. The monitor listens up to %d Hz, so it may not hear it." % (
            highest, MONITOR_MAX_HZ))
    if a.write:
        try:
            with open(CONFIG) as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            sys.exit("aedmon_config.json was not found, nothing saved.")
        cfg.setdefault("audio", {}).update(s)
        tmp = CONFIG + ".tmp"
        with open(tmp, "w") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, CONFIG)
        print("\nSaved into aedmon_config.json. Start the monitor to use them:  sudo systemctl start aed-monitor")
    else:
        print("\nTo save these settings run: python3 beepcal.py --file <this recording> --write  (use --keep to keep the sound),")
        print("or paste the lines above to me.")


if __name__ == "__main__":
    main()
