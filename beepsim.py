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


def simulate_slow(path, a, rate=RATE, keep_all=False):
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


DB, DF = 0.985, 0.9975   # how fast the monitor learns the background spectrum and loudness (per quiet slice)


def _ema(x0, xs, dec):
    """Values before each step of v <- d*v + (1-d)*x, with d = dec[i] per step (1 = no change), all at once.
    x0: start value (scalar or vector); xs: inputs, shape (L,) or (L, B)."""
    L = len(dec)
    P = np.concatenate(([1.0], np.cumprod(dec)))       # P[j] = product of the first j factors
    w = (1.0 - dec) / P[1:]
    if xs.ndim == 2:
        acc = np.cumsum(w[:, None] * xs, axis=0)
        acc = np.vstack((np.zeros((1, xs.shape[1])), acc[:-1]))
        return P[:L, None] * (x0[None, :] + acc)
    acc = np.concatenate(([0.0], np.cumsum(w * xs)[:-1]))
    return P[:L] * (x0 + acc)


def simulate(path, a, rate=RATE, keep_all=False):
    """Same result as simulate_slow, but quiet stretches are computed in bulk (fast enough for a Pi 3)."""
    return simulate_many(path, [a], rate, keep_all)[0]


class _Run:
    """The detector state for one set of settings."""
    def __init__(self, a, rate):
        self.lo, self.hi = sorted((a["freq_min"], a["freq_max"]))
        self.snr, self.loud_x, self.min_rms = a.get("snr", 6), a.get("loud_x", 3), a.get("min_rms", 0)
        self.sweep, self.max_len = a.get("sweep", 400), a.get("max_len", 0.6)
        self.k0, self.k1 = int(self.lo * N / rate), int(self.hi * N / rate) + 1
        self.bg = self.floor = None
        self.idx, self.ratio, self.rms, self.bf, self.fl = [], [], [], [], []

    def chunk(self, sp, rmsv, c0, rate):
        band = sp[:, self.k0:self.k1]
        L, nb = band.shape
        kk = band.argmax(axis=1)
        a0s = np.maximum(kk - 2, 0)
        offs = a0s[:, None] + np.arange(5)[None, :]
        cols = np.clip(offs, 0, nb - 1)
        valid = offs < np.minimum(kk[:, None] + 3, nb)
        num = (np.take_along_axis(band, cols, axis=1) * valid).sum(axis=1)
        pos, step = 0, 64
        while pos < L:
            if self.bg is None:
                if rmsv[pos] > 0:                      # the very first sound: the monitor starts from it
                    self.bg, self.floor = band[pos].copy(), float(rmsv[pos])
                else:
                    pos += 1
                    continue
            end = min(L, pos + step)
            r = rmsv[pos:end]
            live = r > 0
            bgs = _ema(self.bg, band[pos:end], np.where(live, DB, 1.0))   # background before each slice
            fls = _ema(self.floor, r, np.where(live, DF, 1.0))
            den = (np.take_along_axis(bgs, cols[pos:end], axis=1) * valid[pos:end]).sum(axis=1) + 1e-9
            ratio = num[pos:end] / den
            on = live & (ratio >= 0.7 * self.snr) & (r >= self.loud_x * fls) & (r >= self.min_rms)
            hit = np.flatnonzero(on)
            if not len(hit):                           # all quiet: move the state past the whole stretch
                last = end - pos - 1
                if live[last]:
                    self.bg = DB * bgs[last] + (1 - DB) * band[end - 1]
                    self.floor = DF * fls[last] + (1 - DF) * r[last]
                else:
                    self.bg, self.floor = bgs[last].copy(), float(fls[last])
                pos, step = end, min(step * 2, 2048)
                continue
            f = int(hit[0])                            # a loud slice: the state does not learn from it
            self.bg, self.floor = bgs[f].copy(), float(fls[f])
            g = pos + f
            self.idx.append(c0 + g)
            self.ratio.append(round(float(ratio[f]), 1))
            self.rms.append(float(r[f]))
            self.bf.append(int(round((self.k0 + int(kk[g])) * rate / N)))
            self.fl.append(self.floor)
            pos, step = g + 1, 64

    def beeps(self, nhop, rate, keep_all):
        """Loud slices with less than 0.2 s of quiet between them form one beep; each is judged."""
        hop_s, win = HOP / float(rate), N / float(rate)
        gap_end = int(math.ceil(0.2 / hop_s - 1e-9))
        out, i, ix = [], 0, self.idx
        while i < len(ix):
            j = i
            while j + 1 < len(ix) and ix[j + 1] - ix[j] - 1 < gap_end:
                j += 1
            if ix[j] + gap_end > nhop - 1:            # the sound ended before the beep was judged
                break
            cur = {"a0": (ix[i] + 1) * hop_s - win, "a1": (ix[j] + 1) * hop_s, "f0": self.bf[i], "f1": self.bf[j],
                   "pk": self.bf[i:j + 1], "floor": self.fl[i], "ratio": 0.0, "freq": 0, "rms": 0.0}
            for m in range(i, j + 1):
                if self.ratio[m] >= cur["ratio"]:
                    cur["rms"], cur["ratio"], cur["freq"] = self.rms[m], self.ratio[m], self.bf[m]
            ev = judge(cur, self.snr, self.sweep, self.max_len)
            if ev["ok"] or keep_all:
                out.append(ev)
            i = j + 1
        return out


def simulate_many(path, settings, rate=RATE, keep_all=False):
    """simulate() for several sets of settings in one pass over the sound (the spectrum is computed once)."""
    hann = np.hanning(N)
    raw = np.memmap(path, dtype="<i2", mode="r")
    nhop = len(raw) // HOP
    runs = [_Run(a, rate) for a in settings]
    kmax = max(r.k1 for r in runs)
    for c0 in range(1, nhop, CHUNK):
        c1 = min(nhop, c0 + CHUNK)
        seg = np.asarray(raw[(c0 - 1) * HOP:c1 * HOP], dtype=np.float64)
        half = seg.reshape(-1, HOP)                    # slice w = half slices w-1 and w (works on 32-bit Pis too)
        fr = np.hstack((half[:-1], half[1:]))
        fr -= fr.mean(axis=1, keepdims=True)
        rmsv = np.sqrt((fr * fr).sum(axis=1) / N)
        sp = np.abs(np.fft.rfft(fr * hann, axis=1)[:, :kmax]) ** 2
        for r in runs:
            r.chunk(sp, rmsv, c0, rate)
    return [r.beeps(nhop, rate, keep_all) for r in runs]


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
