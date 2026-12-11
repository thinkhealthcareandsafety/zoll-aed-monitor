#!/usr/bin/env python3
"""ZOLL AED Plus live view + setup in the browser (no box or rule needed to start).
Pi:  python3 zolllive.py --stop-monitor     PC browser:  http://<pi-ip>:8080
Page: drag a box on the picture round the window -> Save box; show tick/X/blank on the AED and press
Record (press again to stop); Learn; then the right side reads READY / NOT READY live. Ctrl+C stops."""
import argparse, contextlib, io, json, os, subprocess, sys, threading, time
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from PIL import ImageDraw
import zolltrain as zt
from zollwindow import box_pixels, classify, features

S = {"jpg": b"", "label": "starting", "conf": 0.0, "f": {}, "t": "", "box": zt.load_json(zt.BOX, {}).get("box"),
     "model": zt.load_json(zt.MODEL), "rec": None, "log": "", "n": 0}
SHOW = {"tick": ("READY", "#1a9d3a"), "x": ("NOT READY", "#d32f2f"), "blank": ("NO SIGNAL", "#757575"),
        "unclear": ("UNCLEAR", "#f9a825"), "starting": ("STARTING", "#555"), "nobox": ("DRAW THE BOX", "#555"),
        "nomodel": ("LEARN FIRST", "#555")}

PAGE = """<!doctype html><meta charset=utf-8><title>ZOLL AED Plus</title>
<meta name=viewport content="width=device-width,initial-scale=1"><body style="margin:0;font-family:sans-serif;background:#111;color:#fff"><div style="display:flex;flex-wrap:wrap;min-height:100vh">
<div style="flex:1;padding:8px;text-align:center"><div style="position:relative;display:inline-block">
<img id=v src="/video" draggable=false style="max-width:100%;max-height:78vh;cursor:crosshair;touch-action:none"><div id=b style="position:absolute;border:3px dashed #0af;display:none;pointer-events:none"></div></div>
<div style="margin-top:8px">Drag a box round the window: <button onclick=save()>Save box</button><br><br>
Show it on the AED, then press (again to stop):
<button onclick="rec('tick')">Record TICK</button> <button onclick="rec('x')">Record X</button> <button onclick="rec('blank')">Record BLANK</button>
<button onclick=fit()>Learn</button><pre id=l style="text-align:left;font-size:12px;max-height:12vh;overflow:auto"></pre></div></div>
<div id=p style="flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center">
<div id=s style="font-size:5vw;font-weight:bold">...</div><div id=d style="margin-top:2vh;font-size:1.4vw"></div></div></div>
<script>let sx,sy,bx=null;const v=document.getElementById('v'),b=document.getElementById('b');
function pt(e){let r=v.getBoundingClientRect();return[Math.min(1,Math.max(0,(e.clientX-r.left)/r.width)),Math.min(1,Math.max(0,(e.clientY-r.top)/r.height))]}
function draw(x,y,w,h){let r=v.getBoundingClientRect();b.style.display='block';b.style.left=x*r.width+'px';b.style.top=y*r.height+'px';b.style.width=w*r.width+'px';b.style.height=h*r.height+'px'}
v.onpointerdown=e=>{[sx,sy]=pt(e);bx=null};
v.onpointermove=e=>{if(sx==null)return;let[x,y]=pt(e);bx=[Math.min(sx,x),Math.min(sy,y),Math.abs(x-sx),Math.abs(y-sy)];draw(...bx)};
window.onpointerup=()=>{sx=null};
async function save(){if(bx&&bx[2]>.005){await fetch('/setbox?b='+bx.join(','));l.textContent='box saved'}else l.textContent='drag a box first'}
async function rec(x){await fetch('/rec?label='+x)} async function fit(){l.textContent='learning...';await fetch('/fit')}
setInterval(async()=>{try{let j=await (await fetch('/status')).json();p.style.background=j.colour;s.textContent=j.text;
d.textContent=j.label+' conf '+j.conf+'  green '+j.green+'%  red '+j.red+'%  '+j.time+(j.rec?'   RECORDING '+j.rec+' ('+j.n+')':'');
if(j.log)l.textContent=j.log;if(j.box&&!bx)draw(...j.box)}catch(e){s.textContent='NO LINK'}},500)</script>"""


def worker(cam):
    last = lastrec = 0
    while True:
        img = cam.frame()
        box, model, now = S["box"], S["model"], time.time()
        lab, c, f = "nobox", 0.0, {}
        if box:
            crop = img.crop(box_pixels(box, img.size))
            f = features(crop)
            lab, c = ("nomodel", 0.0) if not model else classify(model, f)
            if S["rec"] and now - lastrec >= 1:
                lastrec = now
                folder = os.path.join(zt.TRAIN, S["rec"])
                os.makedirs(folder, exist_ok=True)
                crop.save(os.path.join(folder, time.strftime("%Y%m%d-%H%M%S") + "-%03d_live.png" % (int(now * 1000) % 1000)))
                S["n"] += 1
        if now - last >= 0.5:
            last = now
            vis = img.copy()
            if box:
                ImageDraw.Draw(vis).rectangle(box_pixels(box, vis.size), outline=SHOW[lab][1], width=4)
            vis.thumbnail((960, 720))
            b = io.BytesIO(); vis.save(b, "JPEG", quality=75)
            S.update(jpg=b.getvalue(), label=lab, conf=c, f=f, t=time.strftime("%H:%M:%S"))


def fit():
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            zt.cmd_fit(SimpleNamespace(min_conf=0.6))
    except SystemExit as e:
        out.write(str(e))
    S["log"] = out.getvalue()[-1500:]
    S["model"] = zt.load_json(zt.MODEL)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, body, ctype="application/json"):
        self.send_response(200); self.send_header("Content-Type", ctype); self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/status":
            txt, col = SHOW[S["label"]]
            self.send(json.dumps({"text": txt, "colour": col, "label": S["label"], "conf": S["conf"],
                                  "green": round(S["f"].get("green", 0) * 100, 1), "red": round(S["f"].get("red", 0) * 100, 1),
                                  "time": S["t"], "rec": S["rec"], "n": S["n"], "log": S["log"], "box": S["box"] and [
                                      S["box"][0], S["box"][1], S["box"][2], S["box"][3]]}).encode())
            S["log"] = ""
        elif u.path == "/setbox":
            S["box"] = [float(x) for x in q["b"][0].split(",")]
            zt.save_json(zt.BOX, {"box": S["box"]}); self.send(b"{}")
        elif u.path == "/rec":
            lab = q["label"][0]
            S["rec"], S["n"] = (None if S["rec"] == lab else lab), 0
            self.send(b"{}")
        elif u.path == "/fit":
            S["rec"] = None; fit(); self.send(b"{}")
        elif u.path == "/video":
            self.send_response(200); self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=f"); self.end_headers()
            try:
                while True:
                    j = S["jpg"]
                    if j:
                        self.wfile.write(b"--f\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(j) + j + b"\r\n")
                    time.sleep(0.5)
            except OSError:
                pass
        else:
            self.send(PAGE.encode(), "text/html")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stop-monitor", action="store_true")
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    stopped = False
    if subprocess.run(["systemctl", "is-active", "--quiet", "aed-monitor"]).returncode == 0:
        if not a.stop_monitor:
            sys.exit("Monitor holds the camera: add --stop-monitor")
        subprocess.run(["sudo", "systemctl", "stop", "aed-monitor"]); stopped = True; time.sleep(2)
    cam = zt.Camera(1280, 960, 4)
    try:
        threading.Thread(target=worker, args=(cam,), daemon=True).start()
        ips = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.split() if os.name != "nt" else []
        print("\nOPEN THIS IN THE BROWSER (type it in the address bar, with http://):")
        for ip in ips or ["<pi-ip>"]:
            print("    http://%s:%d" % (ip, a.port))
        print("(Ctrl+C stops)\n", flush=True)
        ThreadingHTTPServer(("0.0.0.0", a.port), H).serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        cam.close()
        if stopped:
            subprocess.run(["sudo", "systemctl", "start", "aed-monitor"])


if __name__ == "__main__":
    main()
