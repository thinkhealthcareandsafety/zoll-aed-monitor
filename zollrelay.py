#!/usr/bin/env python3
"""ZOLL trainer relay: runs on Render. The Pi (zollremote.py) pushes its camera picture here and picks up the
commands you give in the browser (draw box, record tick / X / blank, learn). Nothing is stored here: the
close-ups and the rule stay on the Pi. Only the Python standard library.

Environment: ZOLL_PI_TOKEN (the Pi's secret), ZOLL_PASSWORD (browser login, user name "zoll"), PORT (Render sets it)."""
import base64
import hmac
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PI_TOKEN = os.environ.get("ZOLL_PI_TOKEN", "")
PASSWORD = os.environ.get("ZOLL_PASSWORD", "")
MAX_FRAME = 600_000
LOCK = threading.Lock()
ST = {"jpg": b"", "status": {}, "seen": 0.0, "cmds": []}

PAGE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>ZOLL AED Plus trainer</title>
<body style="margin:0;font-family:sans-serif;background:#111;color:#fff"><div style="display:flex;flex-wrap:wrap;min-height:100vh">
<div style="flex:1 1 520px;padding:8px;text-align:center"><div style="position:relative;display:inline-block">
<img id=v draggable=false style="max-width:100%;max-height:70vh;cursor:crosshair;background:#222;min-width:320px;min-height:240px"><div id=b style="position:absolute;border:3px dashed #0af;display:none;pointer-events:none"></div></div>
<div style="margin-top:8px">1. Drag a box round the status window: <button onclick=save()>Save box</button><br><br>
2. Show it on the AED, then press (press again to stop):<br>
<button onclick="rec('tick')">Record TICK</button> <button onclick="rec('x')">Record X</button> <button onclick="rec('blank')">Record BLANK</button><br><br>
3. <button onclick=fit()>Learn</button><pre id=l style="text-align:left;font-size:12px;max-height:18vh;overflow:auto;white-space:pre-wrap"></pre></div></div>
<div id=p style="flex:1 1 300px;display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:30vh">
<div id=s style="font-size:clamp(28px,5vw,64px);font-weight:bold">...</div><div id=d style="margin-top:2vh;font-size:16px;text-align:center"></div></div></div>
<script>let sx,sy,bx=null,tick=0;const v=document.getElementById('v'),b=document.getElementById('b');
function pt(e){let r=v.getBoundingClientRect();return[Math.min(1,Math.max(0,(e.clientX-r.left)/r.width)),Math.min(1,Math.max(0,(e.clientY-r.top)/r.height))]}
function draw(x,y,w,h){let r=v.getBoundingClientRect();b.style.display='block';b.style.left=x*r.width+'px';b.style.top=y*r.height+'px';b.style.width=w*r.width+'px';b.style.height=h*r.height+'px'}
v.onmousedown=e=>{[sx,sy]=pt(e);bx=null;e.preventDefault()};
v.onmousemove=e=>{if(sx==null)return;let[x,y]=pt(e);bx=[Math.min(sx,x),Math.min(sy,y),Math.abs(x-sx),Math.abs(y-sy)];draw(...bx)};
window.onmouseup=()=>{sx=null};
const post=(q)=>fetch('/cmd?'+q,{method:'POST'});
async function save(){if(bx&&bx[2]>.005){await post('c=setbox&b='+bx.join(','));l.textContent='box sent to the Pi'}else l.textContent='drag a box first'}
async function rec(x){await post('c=rec&label='+x);l.textContent='sent: record '+x+' (press again to stop)'}
async function fit(){l.textContent='learning on the Pi...';await post('c=fit')}
function frame(){v.onload=()=>setTimeout(frame,400);v.onerror=()=>setTimeout(frame,2000);v.src='/frame.jpg?'+(++tick)}frame();
setInterval(async()=>{try{let j=await (await fetch('/status')).json();p.style.background=j.colour;s.textContent=j.text;
d.textContent=j.pi?(j.label+' conf '+j.conf+'  green '+j.green+'%  red '+j.red+'%  '+j.time+(j.rec?'   RECORDING '+j.rec+' ('+j.n+')':'')):'Pi not connected';
if(j.log)l.textContent=j.log;if(j.box&&!bx)draw(...j.box)}catch(e){s.textContent='NO LINK'}},700)</script>"""


def same(a, b):
    return bool(b) and hmac.compare_digest(a.encode(), b.encode())


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, ctype="application/json", code=200, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def pi_ok(self):
        return same(self.headers.get("Authorization", "")[7:], PI_TOKEN)

    def user_ok(self):
        h = self.headers.get("Authorization", "")
        try:
            user, _, pw = base64.b64decode(h[6:]).decode().partition(":") if h.startswith("Basic ") else ("", "", "")
        except Exception:
            return False
        return user == "zoll" and same(pw, PASSWORD)

    def deny(self):
        self.send(b"login needed", "text/plain", 401, [("WWW-Authenticate", 'Basic realm="ZOLL trainer"')])

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/healthz":
            return self.send(b"ok", "text/plain")
        if not self.user_ok():
            return self.deny()
        if u.path == "/frame.jpg":
            with LOCK:
                j = ST["jpg"]
            return self.send(j, "image/jpeg") if j else self.send(b"", "text/plain", 204)
        if u.path == "/status":
            with LOCK:
                d = dict(ST["status"])
                d["pi"] = time.time() - ST["seen"] < 10
                if not d["pi"]:
                    d.update(text="PI OFFLINE", colour="#555")
                ST["status"]["log"] = ""
            return self.send(json.dumps(d).encode())
        self.send(PAGE.encode(), "text/html; charset=utf-8")

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/pi/push":
            if not self.pi_ok():
                return self.send(b"{}", code=403)
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_FRAME:
                return self.send(b"{}", code=413)
            jpg = self.rfile.read(n)
            try:
                st = json.loads(base64.b64decode(self.headers.get("X-Status", "")) or b"{}")
            except ValueError:
                st = {}
            with LOCK:
                if jpg:
                    ST["jpg"] = jpg
                log = st.get("log") or ST["status"].get("log", "")
                ST["status"] = dict(st, log=log)
                ST["seen"] = time.time()
                cmds, ST["cmds"] = ST["cmds"], []
            return self.send(json.dumps(cmds).encode())
        if u.path == "/cmd":
            if not self.user_ok():
                return self.deny()
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            c = q.get("c")
            cmd = None
            if c == "setbox":
                try:
                    b = [float(x) for x in q["b"].split(",")]
                except (KeyError, ValueError):
                    b = []
                if len(b) == 4 and all(0 <= x <= 1 for x in b) and b[2] > 0.003 and b[3] > 0.003:
                    cmd = {"c": "setbox", "b": b}
            elif c == "rec" and q.get("label") in ("tick", "x", "blank"):
                cmd = {"c": "rec", "label": q["label"]}
            elif c == "fit":
                cmd = {"c": "fit"}
            if not cmd:
                return self.send(b"{}", code=400)
            with LOCK:
                ST["cmds"] = (ST["cmds"] + [cmd])[-20:]
            return self.send(b"{}")
        self.send(b"{}", code=404)


def main():
    if not PI_TOKEN or not PASSWORD or len(PI_TOKEN) < 16 or len(PASSWORD) < 8:
        raise SystemExit("Set ZOLL_PI_TOKEN (16+ characters) and ZOLL_PASSWORD (8+ characters)")
    port = int(os.environ.get("PORT", "10000"))
    print("ZOLL trainer relay on port", port, flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()


if __name__ == "__main__":
    main()
