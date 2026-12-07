"""When should a cabinet's camera record evidence? Pure functions and a small gate, no Raspberry Pi needed.

The status-light detector in aedmon.py keeps watching all the time. This policy only decides when a short
clip is recorded and uploaded to the platform: every `interval_minutes` for `duration_seconds` (default: 2 minutes
in each 30), and on trigger events (beeps, loud noise, door opened, AED status becoming a problem).
"""
import collections


def schedule_window(now, sched):
    """(start, end) of the scheduled recording window that contains `now`, or None.
    Windows start on wall-clock multiples of the interval plus the offset (00:00, 00:30 ... by default)."""
    if not sched.get("enabled", True):
        return None
    step = max(60, int(sched["interval_minutes"]) * 60)
    off = int(sched.get("offset_minutes", 0)) * 60
    start = ((now - off) // step) * step + off
    end = start + int(sched["duration_seconds"])
    return (start, end) if start <= now < end else None


def next_window_start(now, sched):
    step = max(60, int(sched["interval_minutes"]) * 60)
    off = int(sched.get("offset_minutes", 0)) * 60
    return ((now - off) // step + 1) * step + off


class TriggerGate:
    """Cooldown between trigger clips and a daily cap, so a noisy room cannot fill the disk or the uplink."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.last = -1e18
        self.day = None
        self.count = 0

    def allow(self, now):
        day = int(now // 86400)
        if day != self.day:
            self.day, self.count = day, 0
        if self.count >= self.cfg["max_clips_per_day"]:
            return False
        if now - self.last < self.cfg["cooldown_seconds"]:
            return False
        self.last = now
        self.count += 1
        return True


def beep_trigger(beep_times, now, trig):
    """True when at least min_beeps beeps were heard within window_seconds."""
    if not trig.get("enabled"):
        return False
    return sum(1 for b in beep_times if 0 <= now - b <= trig["window_seconds"]) >= trig["min_beeps"]


def loud_trigger(rms, trig):
    return bool(trig.get("enabled")) and rms is not None and rms >= trig["rms_threshold"]


class TriggerWatcher:
    """Edge-detects the trigger conditions so one long beep series gives one clip, not one per second."""

    def __init__(self):
        self.prev = collections.defaultdict(bool)

    def rising(self, name, active):
        was, self.prev[name] = self.prev[name], bool(active)
        return bool(active) and not was
