#!/usr/bin/env python3
"""
Learn the AED's chirp from a long recording and work out the beep detector settings by itself.

The AED chirps in bursts: a few chirps close together (for example 6 chirps within 10 seconds),
then it is silent until the next burst (for example 30 minutes later). This finds those bursts
in the sound, checks that they repeat on that rule, measures the chirp (pitch, length, loudness)
and proposes the audio settings for the monitor, with the false beeps per hour they would give.

Used by the "Learn the AED beep" command from AED Central (the cabinet listens for 2 hours, then
runs this), and by hand:

    python3 beeplearn.py --file data/beeplearn.raw                   # 8000 Hz raw sound, 6 chirps / 10 s / 30 min
    python3 beeplearn.py --file day.wav --chirps 4 --interval-minutes 15 --json

Prints a short report, or one JSON object with --json:
    {"ok": bool, "apply": bool, "message": str, "settings": {...}, ...}
"apply" is true only when the result is reliable enough to use without a person checking it.
"""
import argparse
import json
import math
import statistics
import sys

import beepcal

PITCH_TOL = 400         # Hz: chirps of one burst (and bursts of one AED) have about the same pitch
MAX_CHIRP_S = 1.0       # longer tones are not chirps
FALSE_PER_HOUR_OK = 4.0  # more false beeps than this per hour: do not apply by itself


def find_bursts(events, chirps, burst_seconds):
    """Groups of at least `need` similar chirps within the burst time. Returns a list of event lists."""
    need = max(2 if chirps <= 2 else 3, int(math.ceil(0.6 * chirps)))
    window = burst_seconds * 1.5 + 1.0
    ev = [e for e in events if e["dur"] <= MAX_CHIRP_S]
    out, i = [], 0
    while i < len(ev):
        t0, f0 = ev[i]["t"], ev[i]["f_peak"]
        j = i
        while j < len(ev) and ev[j]["t"] <= t0 + window:
            j += 1
        group = [e for e in ev[i:j] if abs(e["f_peak"] - f0) <= PITCH_TOL]
        if need <= len(group) <= 2 * chirps + 2:
            out.append(group)
            i = j
        else:
            i += 1
    return out


def by_pitch(bursts):
    """The bursts of the most common pitch (the AED; other repeating sounds have another pitch)."""
    best = []
    for b in bursts:
        f = statistics.median(e["f_peak"] for e in b)
        same = [c for c in bursts if abs(statistics.median(e["f_peak"] for e in c) - f) <= PITCH_TOL]
        if len(same) > len(best):
            best = same
    return best


def gap_fits(gap, interval):
    k = round(gap / interval)
    return k >= 1 and abs(gap - k * interval) <= 0.3 * interval


def learn(floor, events, total, chirps=6, burst_seconds=10, interval_minutes=30):
    interval = interval_minutes * 60.0
    res = {"ok": False, "apply": False, "settings": None, "bursts": 0, "events": len(events),
           "noise_rms": round(floor), "listened_minutes": round(total / 60.0, 1)}
    bursts = by_pitch(find_bursts(events, chirps, burst_seconds))
    res["bursts"] = len(bursts)
    if not bursts:
        res["message"] = ("No chirp bursts heard in %d min (%d loud sounds). Is the AED in the cabinet, is the "
                          "microphone near its speaker, and does it chirp %d times every %d min?"
                          % (total // 60, len(events), chirps, interval_minutes))
        return res
    starts = [b[0]["t"] for b in bursts]
    gaps = [y - x for x, y in zip(starts, starts[1:])]
    fit = [g for g in gaps if gap_fits(g, interval)]
    mem = [e for b in bursts for e in b]
    s = beepcal.propose(mem)
    mem_ids = {id(e) for e in mem}
    others = [e for e in events if id(e) not in mem_ids]
    false = sum(1 for e in others if beepcal.passes(e, s))
    miss = sum(1 for e in mem if not beepcal.passes(e, s))
    fph = false * 3600.0 / max(total, 1.0)
    ff = statistics.median(e["f_first"] for e in mem)
    fl = statistics.median(e["f_last"] for e in mem)
    per = statistics.median(len(b) for b in bursts)
    res.update({"ok": True, "settings": s, "chirps_per_burst": per, "pitch_start": round(ff), "pitch_end": round(fl),
                "chirp_seconds": round(statistics.median(e["dur"] for e in mem), 2),
                "interval_minutes_heard": round(statistics.median(gaps) / 60.0, 1) if gaps else None,
                "false_per_hour": round(fph, 1), "missed": miss, "chirps": len(mem)})
    what = "%d burst%s of about %d chirps, %d->%d Hz" % (len(bursts), "" if len(bursts) == 1 else "s", per, ff, fl)
    if gaps:
        what += ", every %.0f min" % (statistics.median(gaps) / 60.0)
    why = []
    if len(bursts) < 2:
        why.append("only one burst heard (need two)")
    elif not fit:
        why.append("the bursts did not repeat every %d min" % interval_minutes)
    if fph > FALSE_PER_HOUR_OK:
        why.append("other sounds would give %.1f false beeps per hour" % fph)
    if miss:
        why.append("%d chirps would still be missed" % miss)
    if max(e["f_last"] for e in mem) > beepcal.MONITOR_MAX_HZ - 100:
        why.append("the chirp is near the highest pitch the monitor can hear")
    res["apply"] = not why
    sets = "%d-%d Hz, strength %s, sweep %s, loudness %sx, length %s s" % (
        s["freq_min"], s["freq_max"], s["snr"], s["sweep"], s["loud_x"], s["max_len"])
    res["message"] = ("Heard %s. %s: %s." % (what, "Settings" if res["apply"] else "Not applied (" + "; ".join(why) + "). Proposed", sets))
    return res


def main():
    ap = argparse.ArgumentParser(description="Learn the AED chirp from a recording")
    ap.add_argument("--file", required=True, help="recording (.wav, or .raw 16-bit mono)")
    ap.add_argument("--rate", type=int, default=8000, help="sample rate of a .raw file (default 8000)")
    ap.add_argument("--chirps", type=int, default=6, help="chirps in one burst (default 6)")
    ap.add_argument("--burst-seconds", type=float, default=10, help="length of one burst (default 10)")
    ap.add_argument("--interval-minutes", type=float, default=30, help="time from one burst to the next (default 30)")
    ap.add_argument("--json", action="store_true", help="print one JSON object")
    a = ap.parse_args()
    try:
        pcm = beepcal.Pcm(a.file, a.rate)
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
        res = learn(floor, events, total, a.chirps, a.burst_seconds, a.interval_minutes)
    if a.json:
        print(json.dumps(res))
    else:
        print(res["message"])
        if res.get("settings"):
            for k, v in res["settings"].items():
                print("  %-9s %s" % (k, v))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
