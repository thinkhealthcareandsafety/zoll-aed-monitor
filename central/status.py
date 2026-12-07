"""Status codes sent by the Pi (same names as STATUS in aedmon.py) and their level."""
LEVEL = {
    "STARTING": "info", "FINDING": "info", "NO_ROI": "warning", "READY": "ok", "ATTENTION": "critical",
    "SERVICE": "critical", "IN_USE": "critical", "DARK": "critical", "IRREGULAR": "warning", "UNCLEAR": "warning",
    "OVEREXPOSED": "warning", "BEEPING": "critical", "CAMERA_ERROR": "critical",
}
TITLE = {
    "READY": "Ready", "ATTENTION": "AED needs attention", "SERVICE": "Service required", "IN_USE": "AED switched on",
    "DARK": "No status flash", "IRREGULAR": "Irregular flashing", "UNCLEAR": "Flash colour unclear",
    "OVEREXPOSED": "Picture too bright", "BEEPING": "AED beeping", "CAMERA_ERROR": "Camera error",
    "NO_ROI": "Light not located", "STARTING": "Starting", "FINDING": "Locating light",
}


def level_of(status):
    return LEVEL.get(status, "warning")
