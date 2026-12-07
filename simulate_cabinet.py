"""Pretend to be a cabinet, to try the central platform without a Pi.

  python simulate_cabinet.py http://127.0.0.1:8090 aede_CODE            enrol and send 48 half-hour reports (a day)
  python simulate_cabinet.py http://127.0.0.1:8090 aede_CODE --problem  last report: red light + hot cabinet
  python simulate_cabinet.py URL --snapshots     also upload 4 pictures for the site gallery (needs Pillow, else a 1x1 dot)
  python simulate_cabinet.py URL --live          stay; push live sensor data and camera pictures while someone has the cabinet page open
The key is kept in sim_key.txt, so later runs can reuse it:  python simulate_cabinet.py URL --key-file
"""
import argparse
import os
import random
import time

import centralagent

ap = argparse.ArgumentParser()
ap.add_argument("url")
ap.add_argument("token", nargs="?")
ap.add_argument("--problem", action="store_true")
ap.add_argument("--hours", type=int, default=24)
ap.add_argument("--snapshots", action="store_true")
ap.add_argument("--live", action="store_true")
a = ap.parse_args()

if a.token:
    key = centralagent.enroll(a.url, a.token, "sim_config.json", "sim", "simulator")["device_key"]
    open("sim_key.txt", "w").write(key)
else:
    key = open("sim_key.txt").read().strip()
tr = centralagent.Transport(a.url, key)
now = time.time()
n = a.hours * 2
reports = []
for i in range(n):
    t = now - (n - 1 - i) * 1800
    last = i == n - 1
    bad = a.problem and last
    temp = 21 + random.random() * 3 + (32 if bad else 0)
    reports.append({
        "report_id": "sim-%d-%d" % (int(now), i), "period_start": t - 1800, "period_end": t, "sent_at": now,
        "buffered": not last, "status": "ATTENTION" if bad else "READY", "detail": "Red flash" if bad else "",
        "fw_version": "sim", "config_version": 0, "ready_share": 0.0 if bad else 1.0, "door": "closed",
        "climate": {"t_avg": temp, "t_min": temp - 1, "t_max": temp + 1, "h_avg": 40 + random.random() * 10, "h_max": 55},
        "system": {"cpu_temp": 50 + random.random() * 10, "cpu": 8, "mem": 30, "wifi": -55 - random.random() * 15},
        "audio": {"listening": True, "beeps": random.choice([0, 0, 0, 1]), "rms": 120},
        "expiry": {}, "events": [{"id": i + 1, "ts": t, "level": "warning" if bad else "info", "code": "SIM",
                                  "message": "Simulated red flash" if bad else "Simulated minute check"}] if (bad or i % 12 == 0) else []})
for k in range(0, n, 20):
    code, resp = tr.post("/api/v1/device/reports", {"reports": reports[k:k + 20]})
    print(code, [r["status"] for r in resp.get("results", [])][:3], resp.get("error", ""))
def picture(n):
    try:
        import io
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (320, 240), (30 + 40 * n, 60, 90))
        ImageDraw.Draw(im).text((20, 100), "simulated picture %d" % n, fill=(255, 255, 255))
        buf = io.BytesIO()
        im.save(buf, "JPEG")
        return buf.getvalue()
    except ImportError:          # smallest valid JPEG
        return bytes.fromhex("ffd8ffe000104a46494600010100000100010000ffdb004300030202020202030202020303030304060404040404080606050609080a0a090809090a0c0f0c0a0b0e0b09090d110d0e0f101011100a0c12131210130f101010ffc9000b080001000101011100ffcc000600101005ffda0008010100003f00d2cf20ffd9")


if a.snapshots:
    for k in range(4):
        t = now - (3 - k) * 3600
        code, resp = tr.post("/api/v1/device/snapshots?name=%s_SIM.jpg&ts=%d&event_id=%d&tag=SIM" % (time.strftime("%Y%m%d-%H%M%S", time.localtime(t)), t, k + 1),
                             raw=picture(k), ctype="image/jpeg")
        print("snapshot", code, resp)

if a.live:
    print("Waiting for someone to open the cabinet page or the live camera; press Ctrl+C to stop.")
    live_left, cam_until, last_push, last_poll, last_pic, frame = 0, 0, 0, 0, 0, 0

    def note(resp):
        global live_left, cam_until
        live_left = (resp.get("live") or {}).get("seconds", 0)
        if (resp.get("camera") or {}).get("active"):
            cam_until = time.time() + 10
    while True:
        t = time.time()
        if live_left <= 0 and t - last_poll >= 3:
            last_poll = t
            code, resp = tr.post("/api/v1/device/poll", {"config_version": 0, "sent_at": t})
            if code == 200:
                note(resp)
        if live_left > 0 and t - last_push >= 5:
            last_push = t
            code, resp = tr.post("/api/v1/device/live", {
                "status": "READY", "audio": {"enabled": True, "rms": 100 + random.random() * 40, "beeps": 0},
                "door": {"enabled": True, "state": "closed"}, "climate": {"enabled": True, "t": 22 + random.random() * 2, "h": 45, "dew": 10},
                "call": {"enabled": True, "state": "idle", "contacts": 2},
                "sys": {"cpu": 8 + random.random() * 5, "temp": 52 + random.random() * 4, "mem": 31, "wifi_dbm": -58},
                "expiry": {"pads_days": 400, "battery_days": 800}})
            live_left = 0 if code != 200 else live_left
            if code == 200:
                note(resp)
        if t < cam_until and t - last_pic >= 2:
            last_pic, frame = t, frame + 1
            code, resp = tr.post("/api/v1/device/live-picture", raw=picture(frame % 5), ctype="image/jpeg")
            if code == 200:
                note(resp)
        time.sleep(1)

print("Done. Look at the Fleet page. Stop sending and wait ~65 minutes to see 'Cabinet offline'.")
