"""The configuration the platform pushes to a cabinet: defaults, validation, and the
organisation -> site -> cabinet merge. Only settings listed here can be set remotely."""
import copy

DEFAULTS = {
    "report_minutes": 30,                 # the scheduled report
    "urgent_push": {"enabled": True, "min_gap_seconds": 120, "door": True},   # a fault (status change) is sent at once, not at the next scheduled report
    "command_poll_seconds": 0,            # 0 = commands arrive with the next report; e.g. 60 = quick polling
    "live_poll_seconds": 60,              # idle poll so the live view can start within about a minute (0 = off, then 30 min)
    "capture": {
        "schedule": {"enabled": False, "interval_minutes": 30, "duration_seconds": 120, "offset_minutes": 0,
                     "fps": 1.0},
        "triggers": {
            "beep": {"enabled": True, "min_beeps": 1, "window_seconds": 120, "clip_seconds": 30},
            "loud_noise": {"enabled": False, "rms_threshold": 4000, "clip_seconds": 30},
            "door_open": {"enabled": True, "clip_seconds": 30},
            "status_problem": {"enabled": True, "clip_seconds": 30},
        },
        "cooldown_seconds": 300,
        "max_clips_per_day": 120,
        "fps": 1.0,
    },
    "live_picture": {"enabled": False, "interval_seconds": 8},   # a refreshed still on the Live page; OFF = no picture leaves the box
    "monitor": {},                        # overrides of the Pi's own settings, only what is set (see LIMITS)
}

# path -> (min, max) for numbers; bool for flags
LIMITS = {
    "report_minutes": (5, 240), "urgent_push.min_gap_seconds": (10, 3600), "command_poll_seconds": (0, 3600), "live_poll_seconds": (0, 3600), "live_picture.interval_seconds": (3, 60),
    "capture.schedule.interval_minutes": (5, 240), "capture.schedule.duration_seconds": (10, 600),
    "capture.schedule.offset_minutes": (0, 239), "capture.schedule.fps": (0.2, 5),
    "capture.triggers.beep.min_beeps": (1, 20), "capture.triggers.beep.window_seconds": (10, 900),
    "capture.triggers.beep.clip_seconds": (5, 300),
    "capture.triggers.loud_noise.rms_threshold": (100, 32000), "capture.triggers.loud_noise.clip_seconds": (5, 300),
    "capture.triggers.door_open.clip_seconds": (5, 300), "capture.triggers.status_problem.clip_seconds": (5, 300),
    "capture.cooldown_seconds": (0, 3600), "capture.max_clips_per_day": (0, 2000), "capture.fps": (0.2, 5),
    "monitor.audio_snr": (1, 30), "monitor.audio_min_rms": (50, 5000), "monitor.audio_beeps_for_alert": (1, 20),
    "monitor.door_open_alert_minutes": (1, 240),
    "monitor.climate_temp_high_warn": (20, 60), "monitor.climate_temp_low_warn": (-10, 20),
}


def _flat(d, p=""):
    for k, v in d.items():
        if k == "monitor":                       # open section: any whitelisted key, checked by LIMITS
            for mk, mv in v.items():
                yield "monitor." + mk, mv
        elif isinstance(v, dict):
            yield from _flat(v, p + k + ".")
        else:
            yield p + k, v


def validate(partial):
    """Check a (partial) config document. Returns a list of problems; empty = fine."""
    problems = []
    if not isinstance(partial, dict):
        return ["The configuration must be an object."]
    base = dict(_flat(DEFAULTS))
    base.update({k: 0.0 for k in LIMITS if k.startswith("monitor.")})
    for path, v in _flat(partial):
        if path not in base:
            problems.append("Unknown setting: %s" % path)
        elif isinstance(base[path], bool):
            if not isinstance(v, bool):
                problems.append("%s must be true or false." % path)
        elif not isinstance(v, (int, float)) or isinstance(v, bool):
            problems.append("%s must be a number." % path)
        elif path in LIMITS and not LIMITS[path][0] <= v <= LIMITS[path][1]:
            problems.append("%s must be between %s and %s." % ((path,) + LIMITS[path]))
    return problems


def merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if k == "monitor" and isinstance(v, dict):
            out[k] = {**out.get(k, {}), **v}
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        elif k in out:
            out[k] = v
    return out


def effective(*layers):
    """DEFAULTS, then the organisation, site and cabinet layers in that order."""
    cfg = copy.deepcopy(DEFAULTS)
    for layer in layers:
        cfg = merge(cfg, layer)
    return cfg
