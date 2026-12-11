#!/usr/bin/env python3
"""ZOLL AED Plus: teach the camera from anywhere. Runs on the Pi, connects OUT to your Render trainer page
(zollrelay.py), so no port forwarding or VPN is needed.

    export ZOLL_URL=https://<your-service>.onrender.com ZOLL_PI_TOKEN=<the same secret as on Render>
    python3 zollremote.py --stop-monitor
Then open the Render URL in any browser (user "zoll", password = ZOLL_PASSWORD on Render): draw the box round the
status window, record tick / X / blank, press Learn, and watch it read READY / NOT READY. Close-ups and the rule
stay on the Pi (data/zoll/). Ctrl+C stops (the monitor is started again)."""
import argparse
import base64
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

import zolllive as zl
import zolltrain as zt


def exec_cmd(c):
    S = zl.S
    if c.get("c") == "setbox":
        b = [float(x) for x in c["b"]]
        S["box"] = b
        zt.save_json(zt.BOX, {"box": b})
    elif c.get("c") == "rec" and c.get("label") in ("tick", "x", "blank"):
        S["rec"], S["n"] = (None if S["rec"] == c["label"] else c["label"]), 0
    elif c.get("c") == "fit":
        S["rec"] = None
        threading.Thread(target=zl.fit, daemon=True).start()


def push_loop(url, token):
    S = zl.S
    while True:
        try:
            txt, col = zl.SHOW[S["label"]]
            st = {"text": txt, "colour": col, "label": S["label"], "conf": S["conf"],
                  "green": round(S["f"].get("green", 0) * 100, 1), "red": round(S["f"].get("red", 0) * 100, 1),
                  "time": S["t"], "rec": S["rec"], "n": S["n"], "log": S["log"], "box": S["box"]}
            S["log"] = ""
            req = urllib.request.Request(url + "/pi/push", data=S["jpg"], method="POST", headers={
                "Authorization": "Bearer " + token, "Content-Type": "image/jpeg",
                "X-Status": base64.b64encode(json.dumps(st).encode()).decode()})
            with urllib.request.urlopen(req, timeout=15) as r:
                for c in json.loads(r.read() or b"[]"):
                    exec_cmd(c)
        except Exception as e:
            print("push failed:", e, flush=True)
            time.sleep(3)
        time.sleep(0.5)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stop-monitor", action="store_true")
    ap.add_argument("--url", default=os.environ.get("ZOLL_URL", ""))
    a = ap.parse_args()
    token = os.environ.get("ZOLL_PI_TOKEN", "")
    url = a.url.rstrip("/")
    if not url.startswith("https://") or not token:
        sys.exit("Set ZOLL_URL (https://...) and ZOLL_PI_TOKEN")
    stopped = False
    if subprocess.run(["systemctl", "is-active", "--quiet", "aed-monitor"]).returncode == 0:
        if not a.stop_monitor:
            sys.exit("Monitor holds the camera: add --stop-monitor")
        subprocess.run(["sudo", "systemctl", "stop", "aed-monitor"])
        stopped = True
        time.sleep(2)
    cam = zt.Camera(1280, 960, 4)
    try:
        threading.Thread(target=zl.worker, args=(cam,), daemon=True).start()
        print("Connected out to", url, "- open it in a browser. Ctrl+C stops.", flush=True)
        push_loop(url, token)
    except KeyboardInterrupt:
        pass
    finally:
        cam.close()
        if stopped:
            subprocess.run(["sudo", "systemctl", "start", "aed-monitor"])


if __name__ == "__main__":
    main()
