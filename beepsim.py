"""
An exact offline copy of the monitor's beep detector (aedmon.Monitor._audio_loop, numpy path, without the
"rhythm" second look that can only add beeps). Runs a recording through it with given audio settings and
returns every beep the monitor would judge, with its measurements and whether it would be accepted.

beeplearn.py uses it to choose settings that the real monitor accepts: it is checked against the monitor's
own code in tests/test_central_beeplearn.py (same sound, same settings -> the same beeps).
"""
import math

import numpy as np

RATE = 8000
N = 400                 # samples per analysed slice (50 ms), as in the monitor
HOP = N // 2            # a new slice every 25 ms
CHUNK = 4000            # slices handled at once


def simulate(path, a, rate=RATE, keep_all=False):
    """Beeps judged by the monitor in a raw 16-bit mono file. `a` is the audio settings section.
    Returns a list of dicts: a0 (start, seconds), dur, f0, f1, freq, ratio, rms, loud (rms / noise floor),
    corr, ok (accepted) and why (reason when not)."""
    lo, hi = sorted((a["freq_min"], a["freq_max"]))
    snr, loud_x, min_rms = a.get("snr", 6), a.get("loud_x", 3), a.get("min_rms", 0)
    sweep, max_len = a.get("sweep", 400), a.get("max_len", 0.6)
    win, hop_s = N / float(rate), HOP / float(rate)
    hann = np.hanning(N)
    k0, k1 = int(lo * N / rate), int(hi * N / rate) + 1
    raw = np.memmap(path, dtype="<i2", mode="r")
    nhop = len(raw) // HOP
    out, bg, floor, cur, off = [], None, None, None, 0
    tn = hop_s                                    # the first half slice only starts the clock
    for c0 in range(1, nhop, CHUNK):              # slice w = half slices w-1 and w
        c1 = min(nhop, c0 + CHUNK)
        idx = np.arange(c0, c1)
        fr = np.stack([raw[(i - 1) * HOP:(i + 1) * HOP] for i in idx]).astype(np.float64)
        fr -= fr.mean(axis=1, keepdims=True)
        rmsv = np.sqrt((fr * fr).sum(axis=1) / N)
        band = (np.abs(np.fft.rfft(fr * hann, axis=1)) ** 2)[:, k0:k1]
        kk = band.argmax(axis=1)
        for j in range(len(idx)):
            tn += hop_s
            rms = float(rmsv[j])
            on, tone = False, None
            if rms > 0:
                b = band[j]
                if bg is None or len(bg) != len(b):
                    bg = b.copy()
                k = int(kk[j])
                a0_, a1_ = max(k - 2, 0), k + 3
                ratio = float(b[a0_:a1_].sum() / (bg[a0_:a1_].sum() + 1e-9))
                tone = (int(round((k0 + k) * rate / N)), round(ratio, 1))
                if floor is None:
                    floor = rms
                on = ratio >= 0.7 * snr and rms >= loud_x * floor and rms >= min_rms
                if not on:
                    floor = 0.9975 * floor + 0.0025 * rms
                    bg = 0.985 * bg + 0.015 * b
            if on:
                off = 0
                if cur is None:
                    cur = {"a0": tn - win, "ratio": 0.0, "freq": 0, "rms": 0.0, "f0": tone[0], "pk": [],
                           "floor": floor}
                cur["a1"], cur["f1"] = tn, tone[0]
                cur["pk"].append(tone[0])
                if tone[1] >= cur["ratio"]:
                    cur["rms"], cur["ratio"], cur["freq"] = rms, tone[1], tone[0]
            elif cur is not None:
                off += 1
                if off * hop_s >= 0.2:
                    ev = judge(cur, snr, sweep, max_len)
                    if ev["ok"] or keep_all:
                        out.append(ev)
                    cur, off = None, 0
    return out


def judge(cur, snr, sweep, max_len):
    """The monitor's _log_beep test (numpy path)."""
    dur = round(cur["a1"] - cur["a0"], 2)
    rise = cur["f1"] - cur["f0"]
    pk = cur["pk"]
    corr = float(np.corrcoef(np.arange(len(pk)), pk)[0, 1]) if len(pk) >= 3 and len(set(pk)) > 1 else float("nan")
    ev = {"a0": cur["a0"], "dur": dur, "f0": cur["f0"], "f1": cur["f1"], "freq": cur["freq"], "ratio": cur["ratio"],
          "rms": cur["rms"], "loud": cur["rms"] / cur["floor"] if cur["floor"] else 0.0, "corr": corr,
          "rise": rise, "ok": False, "why": ""}
    if cur["ratio"] < snr:
        ev["why"] = "weak"
    elif dur > max_len:
        ev["why"] = "long"
    elif sweep and rise < sweep:
        ev["why"] = "no rise"
    elif sweep and (len(pk) < 3 or not (corr >= 0.5)):
        ev["why"] = "not a steady rise"
    else:
        ev["ok"] = True
    return ev


def match(beeps, times, tol=0.35):
    """For each time, the beep that starts within tol seconds of it (or None)."""
    starts = np.array([b["a0"] for b in beeps]) if beeps else np.zeros(0)
    out = []
    for t in times:
        if not len(starts):
            out.append(None)
            continue
        i = int(np.argmin(np.abs(starts - t)))
        out.append(beeps[i] if abs(starts[i] - t) <= tol else None)
    return out


def isnan(v):
    return isinstance(v, float) and math.isnan(v)
