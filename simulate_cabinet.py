"""Pretend to be a cabinet, to try the central platform without a Pi.

  python simulate_cabinet.py http://127.0.0.1:8090 aede_CODE            enrol and send 48 half-hour reports (a day)
  python simulate_cabinet.py http://127.0.0.1:8090 aede_CODE --problem  last report: red light + hot cabinet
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
print("Done. Look at the Fleet page. Stop sending and wait ~65 minutes to see 'Cabinet offline'.")
