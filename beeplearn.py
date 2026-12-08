#!/usr/bin/env python3
"""
Learn the AED's chirp from a long recording and work out the beep detector settings by itself.

The AED chirps in bursts: a few chirps close together (for example 6 chirps, 10 seconds apart, so within about 60 seconds),
then it is silent until the next burst (for example 30 minutes later). This finds those bursts
in the sound, checks that they repeat on that rule, measures the chirp (pitch, length, loudness)
and proposes the audio settings for the monitor, with the false beeps per hour they would give.

Used by the "Learn the AED beep" command from AED Central (the cabinet listens for 2 hours, then
runs this), and by hand:

    python3 beeplearn.py --listen 120         # listen 2 hours (type  stop  + Enter, or Ctrl+C, to finish early),
                                              # then analyse, save the settings and restart the monitor
                                              # (run it as the user whose ~/.asoundrc has the microphone, not with sudo)
    python3 beeplearn.py --file day.wav --chirps 4 --interval-minutes 15 --no-apply

Prints a short report, or one JSON object with --json:
    {"ok": bool, "apply": bool, "message": str, "settings": {...}, ...}
"apply" is true only when the result is reliable enough to use without a person checking it.
"""
import argparse
import json
import math
import os
import statistics
import signal
import subprocess
import sys
import threading
import time

import beepcal
from beepcal import np

PITCH_TOL = 400         # Hz: chirps of one burst (and bursts of one AED) have about the same pitch
MAX_CHIRP_S = 0.4       # longer tones are not chirps (the AED chirp: 0.1-0.2 s)
RATE = 8000
FALSE_PER_HOUR_OK = 4.0  # more false beeps than this per hour: do not apply by itself
BURST_KEEP = 0.4        # in a burst, keep sounds at least this share as loud as its loudest chirp
STRONG_X = 3.0          # a chirp is at least this many times louder than the background (faint hiss is 2x)
TONE_MIN = 50           # a chirp is a clean tone: on the cabinet the AED's chirps had a strength of 3000-157000,
                        # every other sound in 1:50 h stayed under 100 (mostly 5-40)


def regular(times):
    """The chirps of one burst come at a steady beat (the cabinet's AED: every 10 s). A missed chirp makes
    one gap twice as long, which is fine; random sounds rarely keep a beat."""
    gaps = [y - x for x, y in zip(times, times[1:])]
    if not gaps:
        return False
    base = statistics.median(gaps)
    if len(gaps) >= 3:                                 # the beat is the most common short gap
        base = statistics.median(sorted(gaps)[:max(2, len(gaps) // 2 + 1)])
    if base < 1.0:
        return False
    near = sum(1 for g in gaps if 0.75 <= g / base <= 1.25)
    return near >= (len(gaps) + 1) // 2 and all(abs(g / base - round(g / base)) <= 0.25 for g in gaps)


def find_bursts(events, chirps, burst_seconds):
    """Groups of at least `need` similar, loud chirps at a steady beat within the burst time.
    Inside a burst only the sounds close to its loudest chirp count (faint sounds of the same pitch nearby
    would pull the settings down). Half the chirps are enough: some are always missed or quieter."""
    need = max(2 if chirps <= 2 else 3, int(math.ceil(0.5 * chirps)))
    window = burst_seconds * 1.5 + 1.0
    ev = [e for e in events if e["dur"] <= MAX_CHIRP_S and e["loud"] >= STRONG_X and e["ratio"] >= TONE_MIN]
    out, i = [], 0
    while i < len(ev):
        t0, f0 = ev[i]["t"], low(ev[i])
        j = i
        while j < len(ev) and ev[j]["t"] <= t0 + window:
            j += 1
        group = [e for e in ev[i:j] if abs(low(e) - f0) <= 2 * PITCH_TOL]
        if group:
            top = max(e["loud"] for e in group)
            group = [e for e in group if e["loud"] >= BURST_KEEP * top]
        if need <= len(group) <= 2 * chirps + 2 and regular([e["t"] for e in group]):
            out.append(group)
            end = group[-1]["t"] + 0.5 * burst_seconds  # the rest of this burst is not a new one
            while i < len(ev) and ev[i]["t"] <= end:
                i += 1
        else:
            i += 1
    return out


def gap_fits(gap, interval):
    k = round(gap / interval)
    return k >= 1 and abs(gap - k * interval) <= 0.2 * interval


def low(e):
    """The lower end of a chirp: its start, or its loudest pitch when the start was missed."""
    return min(e["f_first"], e["f_peak"])


def pitch(b):
    """The start pitch of the chirps: steady. (The loudest pitch of a rising chirp is sometimes its start,
    sometimes its end: on the cabinet 2200 or 3300 Hz, which split one burst in two.)"""
    return statistics.median(low(e) for e in b)


def loudness(b):
    return statistics.median(e["loud"] for e in b)


def chain(group, interval):
    """The most bursts of one group that keep the rule (k x interval from one of them, the closest per k)."""
    best = []
    for a in group:
        ta, picked = a[0]["t"], {}
        for b in group:
            if b is a:
                continue
            g = abs(b[0]["t"] - ta)
            if gap_fits(g, interval):
                k = int(round(g / interval)) * (1 if b[0]["t"] > ta else -1)
                if k not in picked or abs(g - abs(k) * interval) < abs(abs(picked[k][0]["t"] - ta) - abs(k) * interval):
                    picked[k] = b
        c = sorted([a] + list(picked.values()), key=lambda x: x[0]["t"])
        if len(c) > len(best) or (len(c) == len(best) and best and loudness_all(c) > loudness_all(best)):
            best = c
    return best


def loudness_all(bursts):
    return statistics.median(e["loud"] for b in bursts for e in b)


def choose(bursts, interval):
    """The AED: of the sounds that come in bursts, the loudest one whose bursts keep the rule. A faint sound
    that repeats more often (on the cabinet: 2-4x the background every 5 min) loses against the AED (about
    20x every 30 min). Returns (bursts, keeps_the_rule)."""
    if not bursts:
        return [], False
    groups, seen = [], set()
    for b in sorted(bursts, key=lambda x: -loudness(x)):
        if id(b) in seen:
            continue
        g = [c for c in bursts if id(c) not in seen and abs(pitch(c) - pitch(b)) <= 1.5 * PITCH_TOL]
        seen.update(id(c) for c in g)
        groups.append(sorted(g, key=lambda x: x[0]["t"]))
    scored = []
    for g in groups:
        c = chain(g, interval)
        scored.append((len(c) >= 2, loudness_all(c), len(c), c))
    scored.sort(key=lambda x: x[:3], reverse=True)
    if scored[0][0]:
        return scored[0][3], True
    loud = max(groups, key=loudness_all)              # none keeps the rule: show the loudest sound's bursts
    return loud, False


def propose(mem):
    """beepcal's settings, but the pitch range comes from the chirp's start and loudest pitch only: the pitch
    measured in the last 50 ms of a chirp is often the echo or the noise and jumps around."""
    s = beepcal.propose(mem)
    pct = beepcal.pct
    ff, fp = [e["f_first"] for e in mem], [e["f_peak"] for e in mem]
    rise = [e["f_last"] - e["f_first"] for e in mem]
    up = [e["f_last"] for e in mem if e["f_last"] > e["f_first"]]
    lo = min(pct(ff, 5), pct(fp, 5))
    hi = max(pct(fp, 95), pct(up, 50) if up else 0)
    s["freq_min"] = int(beepcal.clamp(round((lo - 300) / 50) * 50, 200, 3800))
    s["freq_max"] = int(beepcal.clamp(round((hi + 300) / 50) * 50, 400, beepcal.MONITOR_MAX_HZ))
    s["freq_max"] = max(s["freq_max"], s["freq_min"] + 200)
    rising = sum(1 for r in rise if r >= 400) / float(len(rise))
    if rising >= 0.9:                                 # every chirp clearly rises: require it (fewer false beeps)
        good = [r for r in rise if r >= 400]
        s["sweep"] = int(round(beepcal.clamp(0.5 * pct(good, 10), 200, 1500) / 50) * 50)
    else:
        s["sweep"] = 0
    return s


def widen(s, margin):
    """Leave room either side of the measured chirp (margin 0.1 = 10%): a slightly lower or higher, quieter
    or longer chirp still counts. Pitch: margin x 1000 Hz more on each side (10% = 100 Hz)."""
    if margin <= 0:
        return dict(s)
    w = dict(s)
    extra = int(round(1000 * margin / 50.0) * 50)
    w["freq_min"] = int(beepcal.clamp(s["freq_min"] - extra, 200, 3800))
    w["freq_max"] = int(beepcal.clamp(s["freq_max"] + extra, 400, beepcal.MONITOR_MAX_HZ))
    w["snr"] = round(max(3.0, s["snr"] * (1 - margin)), 1)
    w["loud_x"] = round(max(1.5, s["loud_x"] * (1 - margin)), 1)
    w["sweep"] = int(round(s["sweep"] * (1 - margin) / 50.0) * 50) if s["sweep"] else 0
    w["max_len"] = round(min(3.0, s["max_len"] * (1 + margin)), 2)
    if "min_rms" in s:
        w["min_rms"] = int(round(s["min_rms"] * (1 - margin)))
    return w


def tune(path, mem, spans, margin, rate=RATE, current=None):
    """Settings chosen with the monitor's own detector (beepsim, an exact copy of it): first it listens to
    the recording with very loose settings and measures every AED chirp as the monitor sees it; then the
    settings are put between the weakest chirp and the strongest other sound, checked on the whole recording,
    and loosened step by step until the monitor catches every chirp it can hear at all.
    Returns (settings, check) or (None, reason)."""
    import beepsim
    pct, clamp = beepcal.pct, beepcal.clamp
    ff, fp = [e["f_first"] for e in mem], [e["f_peak"] for e in mem]
    up = [e["f_last"] for e in mem if e["f_last"] > e["f_first"]]
    lo = clamp(min(pct(ff, 5), pct(fp, 5)) - 500, 200, 3600)
    hi = clamp(max(pct(fp, 95), pct(up, 50) if up else 0) + 500, lo + 300, beepcal.MONITOR_MAX_HZ)
    # measuring settings: loose enough for every chirp (all far above TONE_MIN), strict enough that no
    # background sound joins a chirp (very loose settings made 1.4 s "chirps" out of chirp + noise)
    loose = {"freq_min": int(lo), "freq_max": int(hi), "snr": float(TONE_MIN) * 0.6, "loud_x": STRONG_X, "min_rms": 0,
             "sweep": 0, "max_len": 1.0}
    seen = beepsim.simulate(path, loose, rate, keep_all=True)        # pass 1: measure the chirps
    times = [e["t"] for e in mem]
    hit = beepsim.match(seen, times)
    c = [h for h in hit if h is not None]
    if len(c) < 2:
        return None, "the monitor's detector cannot hear the chirps (%d of %d)" % (len(c), len(times))
    cid = {id(h) for h in c}
    inside = lambda t: any(s0 - 5 <= t <= s1 + 5 for s0, s1 in spans)
    others = [e for e in seen if id(e) not in cid and not inside(e["a0"])]
    cr, cl, cm = [h["ratio"] for h in c], [h["loud"] for h in c], [h["rms"] for h in c]
    snr_c = 0.5 * min(cr)                              # every chirp passes with room to spare
    jr = [e["ratio"] for e in others if e["loud"] >= 1.5]
    snr_j = 1.5 * pct(jr, 99.5) if jr else 3.0         # (nearly) no other sound passes
    snr = (snr_c * snr_j) ** 0.5 if snr_c > snr_j else snr_c
    pk = [h["freq"] for h in c] + [h["f0"] for h in c]   # the whole sweep: from the start to the loudest pitch
    top = [h["f1"] for h in c if h["f1"] > h["freq"]]
    dur = [h["dur"] for h in c]
    s = {"freq_min": int(clamp(round((pct(pk, 3) - 300) / 50.0) * 50, 200, 3800)),
         "freq_max": int(clamp(round((max(pct(pk, 97), pct(top, 50) if top else 0) + 300) / 50.0) * 50, 400,
                               beepcal.MONITOR_MAX_HZ)),
         "snr": round(clamp(snr, 3, 100000), 1),
         "loud_x": round(clamp(0.5 * min(cl), 1.5, 20), 1),
         "min_rms": int(clamp(0.5 * min(cm), 0, 5000)),
         "sweep": 0,
         "max_len": round(clamp(1.5 * max(dur), 0.3, 1.0), 2)}
    s["freq_max"] = max(s["freq_max"], s["freq_min"] + 200)
    if all(h["rise"] >= 300 and not beepsim.isnan(h["corr"]) and h["corr"] >= 0.6 for h in c):
        s["sweep"] = int(round(clamp(0.5 * min(h["rise"] for h in c), 200, 1500) / 50.0) * 50)
    s = widen(s, margin)
    s["max_len"] = min(1.0, s["max_len"])
    # The strength (snr) has a floor AND a ceiling: too high, and the first, quieter slices of a chirp are
    # learned as background, which then hides the rest of the chirp (seen on the cabinet: 19000 caught none).
    # So try a range of strengths in one pass and take the middle of those that catch every chirp with the
    # fewest false beeps. If none catches every chirp, loosen loudness and length too.
    top_snr = max(s["snr"], 30.0)
    snrs, v = [], top_snr
    while v >= 6 and len(snrs) < 14:
        snrs.append(round(v, 1))
        v *= 0.6
    loose_s = dict(s, loud_x=1.5, min_rms=int(s["min_rms"] * 0.5), max_len=min(1.0, round(s["max_len"] * 1.5, 2)),
                   freq_min=max(200, s["freq_min"] - 200), freq_max=min(beepcal.MONITOR_MAX_HZ, s["freq_max"] + 200))
    cands = [dict(s, snr=x) for x in snrs]
    extra = [dict(current)] if current else []
    results = beepsim.simulate_many(path, cands + extra, rate)         # pass 2: check them all at once
    want = [h["a0"] for h in c]
    if extra:
        old = results.pop()
    if max(sum(1 for h in beepsim.match(g, want) if h is not None) for g in results) < len(c):
        more = [dict(loose_s, snr=x) for x in snrs]                    # pass 3, only if needed: looser
        cands += more
        results += beepsim.simulate_many(path, more, rate)
    scored = []
    for i, (cand, got) in enumerate(zip(cands, results)):
        caught = sum(1 for h in beepsim.match(got, want) if h is not None)
        nf = sum(1 for g in got if not inside(g["a0"]))
        scored.append((caught, nf, i))
    best_caught = max(x[0] for x in scored)
    full = [x for x in scored if x[0] == best_caught]
    fewest = min(x[1] for x in full)
    good = [x[2] for x in full if x[1] == fewest]
    strict = [i for i in good if i < len(snrs)] or good          # prefer the stricter loudness settings
    pick = strict[len(strict) // 2]                                # the middle: room either way
    s, got, caught = cands[pick], results[pick], best_caught
    check_range = (min(cands[i]["snr"] for i in strict), max(cands[i]["snr"] for i in strict))
    false = [g for g in got if not inside(g["a0"])]
    per_burst = [sum(1 for g in got if s0 - 1 <= g["a0"] <= s1 + 1) for s0, s1 in spans]
    check = {"caught": caught, "hearable": len(c), "learned": len(times), "false": len(false), "per_burst": per_burst,
             "snr_range": check_range}
    if extra:
        tight = lambda t: any(s0 - 1 <= t <= s1 + 1 for s0, s1 in spans)
        check["before"] = {"caught": sum(1 for g in old if tight(g["a0"])), "false": sum(1 for g in old if not tight(g["a0"]))}
    return s, check


def learn(floor, events, total, chirps=6, burst_seconds=60, interval_minutes=30, margin=0.1, path=None,
          current=None, rate=RATE):
    interval = interval_minutes * 60.0
    res = {"ok": False, "apply": False, "settings": None, "bursts": 0, "events": len(events),
           "noise_rms": round(floor), "listened_minutes": round(total / 60.0, 1), "margin_percent": int(round(margin * 100))}
    bursts, rule_ok = choose(find_bursts(events, chirps, burst_seconds), interval)
    res["bursts"] = len(bursts)
    if not bursts:
        res["message"] = ("No chirp bursts heard in %d min (%d loud sounds). Is the AED in the cabinet, is the "
                          "microphone near its speaker, and does it chirp %d times, %g s apart in all, every %d min?"
                          % (total // 60, len(events), chirps, burst_seconds, interval_minutes))
        return res
    starts = [b[0]["t"] for b in bursts]
    gaps = [y - x for x, y in zip(starts, starts[1:])]
    spans = [(b[0]["t"], b[-1]["t"]) for b in bursts]
    mem = [e for b in bursts for e in b]
    per = statistics.median(len(b) for b in bursts)
    clk = lambda t: time.strftime("%H:%M", time.localtime(res["start"] + t)) if res.get("start") else beepcal.hms(t)
    res["start"] = os.path.getmtime(path) - total if path and os.path.exists(path) else None
    res["burst_times"] = [clk(t) for t in starts]
    why, check = [], None
    if path:
        s, check = tune(path, mem, spans, margin, rate, current)
        if s is None:
            why.append(check)
            s, check = widen(propose(mem), margin), None
    else:
        s = widen(propose(mem), margin)
    if check:
        fph = check["false"] * 3600.0 / max(total, 1.0)
        miss = check["hearable"] - check["caught"]
        res.update({"caught": check["caught"], "hearable": check["hearable"], "per_burst": check["per_burst"]})
    else:
        mem_ids = {id(e) for e in mem}
        fph = sum(1 for e in events if id(e) not in mem_ids and beepcal.passes(e, s)) * 3600.0 / max(total, 1.0)
        miss = sum(1 for e in mem if not beepcal.passes(e, s))
    ff = statistics.median(e["f_first"] for e in mem)
    fl = statistics.median(e["f_peak"] for e in mem)
    res.update({"ok": True, "settings": s, "chirps_per_burst": per, "pitch_start": round(ff), "pitch_end": round(fl),
                "chirp_seconds": round(statistics.median(e["dur"] for e in mem), 2),
                "interval_minutes_heard": round(statistics.median(gaps) / 60.0, 1) if gaps else None,
                "false_per_hour": round(fph, 1), "missed": miss, "chirps": len(mem)})
    what = "%d burst%s of about %d chirps (%s), %d Hz" % (len(bursts), "" if len(bursts) == 1 else "s", per,
                                                         ", ".join(res["burst_times"]), fl)
    if gaps:
        what += ", every %.0f min" % (statistics.median(gaps) / 60.0)
    if len(bursts) < 2:
        why.append("only one burst heard (need two)")
    elif not rule_ok:
        why.append("the bursts did not repeat every %d min" % interval_minutes)
    if fph > FALSE_PER_HOUR_OK:
        why.append("other sounds would give %.1f false beeps per hour" % fph)
    if miss:
        why.append("%d chirps would still be missed" % miss)
    if check and min(check["per_burst"] or [0]) < 2:
        why.append("a burst would give fewer than 2 beeps")
    res["apply"] = not why
    sets = "(margin +/-%d%%) %d-%d Hz, strength %s, sweep %s, loudness %sx, min rms %s, length %s s" % (
        res["margin_percent"], s["freq_min"], s["freq_max"], s["snr"], s["sweep"], s["loud_x"], s.get("min_rms", "-"),
        s["max_len"])
    test = ""
    if check:
        test = " Monitor check on this recording: catches %d of %d chirps, %d false beeps" % (
            check["caught"], check["hearable"], check["false"])
        bc = check.get("before")
        if bc:
            res["before"] = bc
            test += " (old settings: %d chirps, %d false)" % (bc["caught"], bc["false"])
        test += "."
    res["message"] = "Heard %s.%s %s: %s." % (what, test, "Settings" if res["apply"] else "Not applied (" + "; ".join(why) + "). Proposed",
                                             sets)
    res.pop("start", None)
    return res


def monitor_running():
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", "aed-monitor"], stderr=subprocess.DEVNULL).returncode == 0
    except FileNotFoundError:
        return False


def systemctl(action):
    cmd = ["systemctl", action, "aed-monitor"]
    if os.geteuid() != 0:
        cmd = ["sudo"] + cmd                            # asks for the password if needed
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode:
        print("Could not %s the monitor: %s" % (action, r.stdout.decode(errors="replace").strip()))
    return r.returncode == 0


def load_config():
    try:
        with open(beepcal.CONFIG) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_settings(settings):
    cfg = load_config()
    if cfg is None:
        print("aedmon_config.json was not found: nothing saved.")
        return False
    old = dict(cfg.get("audio", {}))
    cfg.setdefault("audio", {}).update(settings)
    tmp = beepcal.CONFIG + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, beepcal.CONFIG)
    with open(beepcal.CONFIG + ".before-beeplearn", "w") as f:      # to go back: copy this over aedmon_config.json
        json.dump({"audio": old}, f, indent=2)
    print("Saved into aedmon_config.json (the old audio settings are in aedmon_config.json.before-beeplearn).")
    return True


class _Piece:
    """A few seconds of samples in memory, shaped like beepcal.Pcm for analyse()."""
    def __init__(self, data, rate):
        self.a, self.rate, self.n = data, rate, len(data)

    def get(self, start, count):
        return self.a[start:start + count].astype(np.float64)

    def close(self):
        pass


class MinuteLog:
    """Once a minute: what was heard in the last minute, and the chirp bursts so far (printed and saved)."""
    def __init__(self, path, rate, chirps, burst_seconds, logpath):  # noqa: D401
        self.path, self.rate, self.chirps, self.burst_seconds = path, rate, chirps, burst_seconds
        self.done, self.recent, self.bursts, self.last_burst = 0, [], [], -1e9
        self.log = open(logpath, "a")

    def line(self, text):
        print(text, flush=True)
        self.log.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text.strip() + "\n")
        self.log.flush()

    def step(self, elapsed, left):
        try:
            with open(self.path, "rb") as f:
                f.seek(self.done * 2)
                raw = f.read()
        except OSError:
            raw = b""
        raw = raw[:len(raw) // 2 * 2]
        a = np.frombuffer(raw, dtype="<i2")
        t0 = self.done / float(self.rate)
        self.done += len(a)
        info = "no sound!"
        if len(a) >= self.rate * 3:
            try:
                floor, evs = beepcal.analyse(_Piece(a, self.rate), lo=800)
            except SystemExit:
                floor, evs = 0, []
            for e in evs:
                e["t"] += t0
            tones = [e for e in evs if e["dur"] <= MAX_CHIRP_S]
            self.recent = [e for e in self.recent if e["t"] >= t0 - 2 * self.burst_seconds] + tones
            new = [b for b in find_bursts(self.recent, self.chirps, self.burst_seconds)
                   if b[0]["t"] > self.last_burst + 2 * self.burst_seconds]
            info = "noise %d, chirp-like tones %d" % (floor, len(tones))
            if tones:
                info += " (%d Hz)" % statistics.median(e["f_peak"] for e in tones)
            for b in new:
                self.bursts.append(b)
                self.last_burst = b[0]["t"]
                info += " | BURST of %d chirps at %s" % (len(b), time.strftime("%H:%M:%S", time.localtime(self.start + b[0]["t"])))
        self.line("  %s  %s recorded, %s left | %s | bursts so far: %d" % (
            time.strftime("%H:%M"), beepcal.hms(elapsed), beepcal.hms(left), info, len(self.bursts)))


def record(device, seconds, path, chirps, burst_seconds):
    """Record until the time is up, 'stop' + Enter, or Ctrl+C, with a log line every minute."""
    cmd = ["arecord", "-q", "-D", device, "-f", "S16_LE", "-r", str(RATE), "-c", "1", "-t", "raw"]
    stop = threading.Event()

    def reader():
        try:
            for line in sys.stdin:
                if line.strip().lower() in beepcal.STOP_WORDS:
                    stop.set()
                    return
        except (OSError, ValueError):
            pass
    threading.Thread(target=reader, daemon=True).start()
    out = open(path, "wb")
    proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.PIPE)
    ml = MinuteLog(path, RATE, chirps, burst_seconds, path[:-4] + ".log")
    t0 = ml.start = time.time()
    next_log = t0 + 60
    ml.line("Listening for up to %s. Type  stop  and press Enter to finish earlier (or Ctrl+C). Log: %s" % (
        beepcal.hms(seconds), ml.log.name))
    try:
        while not stop.is_set() and time.time() - t0 < seconds:
            if proc.poll() is not None:
                err = proc.stderr.read().decode(errors="replace").strip()[:200]
                ml.line("The microphone stopped (%s). Using what was recorded." % err)
                break
            time.sleep(0.5)
            if time.time() >= next_log:
                next_log += 60
                out.flush()
                ml.step(time.time() - t0, max(0, seconds - (time.time() - t0)))
    except KeyboardInterrupt:
        print("\nStopping ...")
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
    out.close()
    ml.line("Recorded %s." % beepcal.hms(time.time() - t0))
    ml.log.close()
    return t0


def use_callers_sound_names():
    """Under sudo, ALSA looks in /root/.asoundrc and cannot find names like mic_plug from the user's own file."""
    user = os.environ.get("SUDO_USER")
    if os.geteuid() == 0 and user:
        import pwd
        try:
            os.environ["HOME"] = pwd.getpwnam(user).pw_dir
        except KeyError:
            pass


def mic_works(device):
    r = subprocess.run(["arecord", "-q", "-D", device, "-f", "S16_LE", "-r", str(RATE), "-c", "1", "-t", "raw", "-d", "1"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return r.returncode == 0, r.stderr.decode(errors="replace").strip().splitlines()[-1:] or [""]


def listen(minutes, device, chirps=6, burst_seconds=60):
    """Record from the microphone. A shared microphone (like mic_plug) is used while the monitor keeps
    running; only when the microphone is busy is the monitor paused. Stops early on 'stop' + Enter or Ctrl+C."""
    use_callers_sound_names()
    os.makedirs(os.path.join(beepcal.HERE, "data"), exist_ok=True)
    path = os.path.join(beepcal.HERE, "data", "beeplearn_%s.raw" % time.strftime("%Y%m%d-%H%M%S"))
    ok, err = mic_works(device)
    paused = False
    if ok:
        print("The microphone is shared: the monitor keeps running while this listens.")
    elif monitor_running() and "busy" in err[0].lower():
        print("The microphone is busy: pausing the monitor while listening (it starts again by itself afterwards) ...")
        paused = systemctl("stop")
        time.sleep(2)                                   # let it release the microphone
    else:
        sys.exit("Could not record from '%s': %s" % (device, err[0]))
    try:
        record(device, minutes * 60, path, chirps, burst_seconds)
    finally:
        if paused:
            print("Starting the monitor again ...")
            systemctl("start")
    return path, paused


def ask(question):
    try:
        return input(question).strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        return False


def main():
    ap = argparse.ArgumentParser(description="Learn the AED chirp and set the beep detector")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--listen", type=float, metavar="MINUTES", help="listen to the microphone for this long (e.g. 120)")
    src.add_argument("--file", help="analyse a recording (.wav, or .raw 16-bit mono) instead")
    ap.add_argument("--device", help="microphone (default: the one in aedmon_config.json)")
    ap.add_argument("--rate", type=int, default=RATE, help="sample rate of a .raw file (default 8000)")
    ap.add_argument("--chirps", type=int, default=6, help="chirps in one burst (default 6)")
    ap.add_argument("--burst-seconds", type=float, default=60, help="time from the first to the last chirp of a burst (default 60)")
    ap.add_argument("--interval-minutes", type=float, default=30, help="time from one burst to the next (default 30)")
    ap.add_argument("--margin", type=float, default=10, help="room either side of the measured chirp, in %% (default 10; 0 = exact)")
    ap.add_argument("--no-apply", action="store_true", help="only show the settings, do not save them")
    ap.add_argument("--keep", action="store_true", help="keep the recorded sound file")
    ap.add_argument("--json", action="store_true", help="print one JSON object (no questions, nothing saved)")
    a = ap.parse_args()
    path, paused = a.file, False
    if a.listen:
        cfg = load_config() or {}
        device = a.device or cfg.get("audio", {}).get("device") or "default"
        print("Microphone: %s.  Rule: %d chirps within %g s, a burst every %g min." % (
            device, a.chirps, a.burst_seconds, a.interval_minutes))
        path, paused = listen(a.listen, device, a.chirps, a.burst_seconds)
        print("\nAnalysing ...", flush=True)
    try:
        pcm = beepcal.Pcm(path, a.rate)
        total = pcm.n / float(pcm.rate)
        floor, events = beepcal.analyse(pcm, lo=800)
        pcm.close()
    except SystemExit as e:                   # analyse() exits on too little sound
        res = {"ok": False, "apply": False, "settings": None, "message": str(e.code or "could not analyse the sound")}
    except (OSError, ValueError) as e:
        res = {"ok": False, "apply": False, "settings": None, "message": "could not read the sound: %s" % e}
    else:
        if len(events) > beepcal.MAX_EVENTS:
            events = sorted(sorted(events, key=lambda e: -e["ratio"])[:beepcal.MAX_EVENTS], key=lambda e: e["t"])
        res = learn(floor, events, total, a.chirps, a.burst_seconds, a.interval_minutes,
                    max(0.0, min(a.margin, 50.0)) / 100.0, path=path, current=(load_config() or {}).get("audio"),
                    rate=a.rate)
    if a.listen:
        if a.keep:
            print("Sound file kept: %s" % path)
        else:
            try:
                os.remove(path)
            except OSError:
                pass
    if a.json:
        print(json.dumps(res))
        return 0 if res["ok"] else 1
    print(res["message"])
    if not res.get("settings"):
        return 1
    for k, v in res["settings"].items():
        print("  %-9s %s" % (k, v))
    if a.no_apply:
        return 0
    if not res["apply"] and not ask("These settings are not reliable. Save them anyway? [y/N] "):
        print("Nothing changed.")
        return 0
    if save_settings(res["settings"]) and monitor_running():
        print("Restarting the monitor to use them ...")
        systemctl("restart")
    elif paused is False and not monitor_running():
        print("Start the monitor to use them:  sudo systemctl start aed-monitor")
    return 0


if __name__ == "__main__":
    sys.exit(main())
