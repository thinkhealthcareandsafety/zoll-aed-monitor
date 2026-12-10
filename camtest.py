#!/usr/bin/env python3
"""
Live camera test with full control (nothing else runs: no detection, no alerts, no database).

    sudo systemctl stop aed-monitor           # the camera can only be used by one program
    python3 camtest.py                        # 15 minutes
    python3 camtest.py 30 --port 8081
    sudo systemctl start aed-monitor          # when finished

Open the address it prints (any user name + the printed password). The page shows the live
picture and a control panel: width, height (any ratio), frames per second, JPEG quality,
brightness (EV), shutter, gain, brightness, contrast, saturation, sharpness, white balance,
noise reduction, metering, exposure mode, flip, zoom (crop), focus. Press "Apply" and the
camera restarts with the new values (about 3 seconds). "Use these settings in the monitor"
writes width, height, fps, EV, shutter and flip into aedmon_config.json (restart the monitor
afterwards). The program stops by itself after the given minutes.
Only needs python3 and rpicam-apps.
"""
import argparse
import base64
import hmac
import http.server
import io
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "aedmon_config.json")
ZOLL_DIR = os.path.join(HERE, "data", "zoll")
TRAIN_DIR = os.path.join(ZOLL_DIR, "train")
MODEL_PATH = os.path.join(ZOLL_DIR, "model.json")
try:
    from PIL import Image
    from zollwindow import box_pixels, classify, features, valid_model
except ImportError:
    Image = None
    box_pixels = classify = features = valid_model = None

CHOICES = {
    "awb": ["auto", "incandescent", "tungsten", "fluorescent", "indoor", "daylight", "cloudy"],
    "denoise": ["auto", "off", "cdn_off", "cdn_fast", "cdn_hq"],
    "metering": ["centre", "spot", "average"],
    "exposure": ["normal", "sport", "short", "long"],
    "af": ["none", "auto", "continuous", "manual"],
}
# name: (type, min, max)  - checked on the Pi, whatever the page sends
RANGES = {
    "width": (int, 64, 4056), "height": (int, 48, 3040), "fps": (int, 1, 60), "quality": (int, 1, 100),
    "ev": (float, -10, 10), "shutter": (int, 0, 1000000), "gain": (float, 0, 16),
    "brightness": (float, -1, 1), "contrast": (float, 0, 32), "saturation": (float, 0, 32),
    "sharpness": (float, 0, 16), "roi_x": (float, 0, 0.95), "roi_y": (float, 0, 0.95),
    "roi_w": (float, 0.05, 1), "roi_h": (float, 0.05, 1), "lens": (float, 0, 32),
}


def saved_camera():
    try:
        with open(CONFIG) as f:
            return json.load(f).get("camera", {})
    except (OSError, ValueError):
        return {}


def default_params():
    c = saved_camera()
    return {"width": 640, "height": 480, "fps": 10, "quality": 60,
            "ev": float(c.get("ev", -1.0)), "shutter": int(c.get("shutter", 0) or 0), "gain": 0.0,
            "brightness": 0.0, "contrast": 1.0, "saturation": 1.0, "sharpness": 1.0,
            "awb": "auto", "denoise": "auto", "metering": "centre", "exposure": "normal",
            "hflip": bool(c.get("flip", True)), "vflip": bool(c.get("flip", True)),
            "roi_x": 0.0, "roi_y": 0.0, "roi_w": 1.0, "roi_h": 1.0,
            "af": "none", "lens": 0.0}


def clean(raw, base):
    """Check every value sent by the page. Returns (params, error)."""
    p = dict(base)
    for k, (typ, lo, hi) in RANGES.items():
        if k in raw:
            try:
                v = typ(float(raw[k]))
            except (TypeError, ValueError):
                return None, "%s must be a number" % k
            if not lo <= v <= hi:
                return None, "%s must be between %g and %g" % (k, lo, hi)
            p[k] = v
    for k, opts in CHOICES.items():
        if k in raw:
            if raw[k] not in opts:
                return None, "%s must be one of: %s" % (k, ", ".join(opts))
            p[k] = raw[k]
    for k in ("hflip", "vflip"):
        if k in raw:
            p[k] = bool(raw[k])
    p["width"] -= p["width"] % 2
    p["height"] -= p["height"] % 2
    if p["roi_x"] + p["roi_w"] > 1.0001 or p["roi_y"] + p["roi_h"] > 1.0001:
        return None, "zoom box goes outside the picture (x + width and y + height must be at most 1)"
    return p, None


def build_cmd(p):
    cmd = ["rpicam-vid", "-t", "0", "-n", "--width", str(p["width"]), "--height", str(p["height"]),
           "--framerate", str(p["fps"]), "--codec", "mjpeg", "--quality", str(p["quality"]),
           "--ev", str(p["ev"]), "--brightness", str(p["brightness"]), "--contrast", str(p["contrast"]),
           "--saturation", str(p["saturation"]), "--sharpness", str(p["sharpness"]),
           "--awb", p["awb"], "--denoise", p["denoise"], "--metering", p["metering"],
           "--exposure", p["exposure"], "-o", "-"]
    if p["shutter"]:
        cmd += ["--shutter", str(p["shutter"])]
    if p["gain"]:
        cmd += ["--gain", str(p["gain"])]
    if p["hflip"]:
        cmd.append("--hflip")
    if p["vflip"]:
        cmd.append("--vflip")
    if (p["roi_x"], p["roi_y"], p["roi_w"], p["roi_h"]) != (0.0, 0.0, 1.0, 1.0):
        cmd += ["--roi", "%g,%g,%g,%g" % (p["roi_x"], p["roi_y"], p["roi_w"], p["roi_h"])]
    if p["af"] == "manual":
        cmd += ["--autofocus-mode", "manual", "--lens-position", str(p["lens"])]
    elif p["af"] in ("auto", "continuous"):
        cmd += ["--autofocus-mode", p["af"]]
    return cmd


class Camera:
    """Runs rpicam-vid (MJPEG) and keeps the newest complete JPEG picture."""

    def __init__(self, params):
        self.params = params
        self.cmd = build_cmd(params)
        self.err = ""
        self.frame, self.seq, self.fps, self.kb = None, 0, 0.0, 0
        self.cond = threading.Condition()
        self.proc = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._errors, daemon=True).start()

    def _errors(self):
        try:
            data = self.proc.stderr.read()
        except (OSError, ValueError):
            return
        lines = [l for l in data.decode("utf-8", "replace").splitlines() if "ERROR" in l or "error" in l]
        self.err = " | ".join(l.strip() for l in lines[-3:])[:300]

    def _read(self):
        buf, n, t0 = b"", 0, time.time()
        while True:
            chunk = self.proc.stdout.read1(65536)    # whatever has arrived (read() would wait for 64 KB)
            if not chunk:
                break
            buf += chunk
            while True:                               # a JPEG starts with FFD8 and ends with FFD9
                a = buf.find(b"\xff\xd8")
                if a < 0:
                    buf = b""
                    break
                b = buf.find(b"\xff\xd9", a + 2)
                if b < 0:
                    buf = buf[a:]
                    break
                jpg, buf = buf[a:b + 2], buf[b + 2:]
                with self.cond:
                    self.frame, self.seq, self.kb = jpg, self.seq + 1, round(len(jpg) / 1024)
                    self.cond.notify_all()
                n += 1
                if time.time() - t0 >= 2:
                    self.fps, n, t0 = round(n / (time.time() - t0), 1), 0, time.time()
        with self.cond:                               # camera program ended
            self.frame = None
            self.cond.notify_all()

    def alive(self):
        return self.proc.poll() is None

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        with self.cond:
            self.cond.notify_all()


class State:
    def __init__(self, params, end_time):
        self.lock = threading.Lock()
        self.cam = Camera(params)
        self.end_time = end_time

    def apply(self, params):
        with self.lock:
            self.cam.stop()
            time.sleep(1)                             # let the camera be released
            self.cam = Camera(params)
        time.sleep(2.5)
        return self.cam


def info(state):
    c = state.cam
    return {"alive": c.alive(), "fps": c.fps, "kb": c.kb, "error": c.err, "cmd": " ".join(c.cmd),
            "params": c.params, "left": max(0, round((state.end_time - time.time()) / 60, 1))}


def save_to_monitor(p):
    try:
        with open(CONFIG) as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return "aedmon_config.json was not found or is not readable (start the monitor once first)."
    cam = cfg.setdefault("camera", {})
    cam.update({"width": p["width"], "height": p["height"], "fps": p["fps"], "ev": p["ev"],
                "shutter": p["shutter"], "flip": bool(p["hflip"] and p["vflip"])})
    tmp = CONFIG + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, CONFIG)
    note = ""
    if p["hflip"] != p["vflip"]:
        note = " (the monitor flips both ways or not at all, so flip was saved as off)"
    return "ok" + note


PAGE = b"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>AED camera test</title>

<style>
:root{color-scheme:dark;--bg:#08111f;--panel:#101d30;--panel2:#14243a;--line:#263b55;--muted:#91a5bc;--text:#eaf2fb;--cyan:#54d6c8;--blue:#6ca8ff;--amber:#f5c56a;--red:#ff7777}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(ellipse at 15% 0%,#17334a 0,transparent 42%),linear-gradient(145deg,#07101d,#0b1728 55%,#101b2b);color:var(--text);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;min-height:100vh}
.topbar{padding:22px clamp(16px,4vw,42px) 18px;border-bottom:1px solid rgba(145,165,188,.16);background:rgba(7,16,29,.55)}
.brand{display:flex;align-items:center;gap:12px;max-width:1500px;margin:auto}
.brand-mark{width:42px;height:42px;border-radius:13px;background:linear-gradient(135deg,#42d6c5,#3679c9);display:grid;place-items:center;color:#061624;font-weight:900;font-size:20px;box-shadow:0 8px 28px #32b9b033}
.brand h1{font-size:19px;line-height:1.2;margin:0;font-weight:750;letter-spacing:.01em}
.brand p{margin:4px 0 0;color:var(--muted);font-size:12px}
.wrap{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(340px,.9fr);align-items:start;gap:18px;padding:22px clamp(12px,3vw,34px) 38px;max-width:1580px;margin:auto}
.pic,.ctl{min-width:0;background:linear-gradient(160deg,rgba(20,36,58,.96),rgba(13,26,43,.96));border:1px solid var(--line);border-radius:18px;padding:18px;box-shadow:0 18px 50px #0004}
.pic{position:sticky;top:14px}
#st{display:flex;align-items:center;gap:8px;color:#9ce8d9;font-size:13px;font-weight:650;padding:0 0 14px}
.frame{position:relative;display:block;width:100%;max-width:100%;border:1px solid #35516c;border-radius:13px;overflow:hidden;background:#02060c;touch-action:none;box-shadow:0 12px 34px #0006}
.pic img{display:block;width:100%;max-width:100%;height:auto;min-height:220px;object-fit:contain;background:#02060c}
.detect-box{position:absolute;left:40%;top:30%;width:20%;height:20%;border:2px solid #ffd45f;box-sizing:border-box;cursor:move;touch-action:none;background:rgba(255,212,95,.10);box-shadow:0 0 0 1px #1118,0 0 18px #ffd45f44}
.detect-box:after{content:"";position:absolute;width:20px;height:20px;right:-8px;bottom:-8px;background:#ffd45f;border:2px solid #172235;border-radius:5px;box-sizing:border-box;cursor:nwse-resize}
.roi-help{color:#eacb83;font-size:12px;margin:12px 0}
a{color:#7cc9ff;text-decoration:none}a:hover{text-decoration:underline}
.ctl{display:grid;gap:12px}
fieldset{border:1px solid var(--line);border-radius:13px;margin:0;padding:13px 14px 14px;background:rgba(6,16,29,.35);min-width:0}
legend{color:var(--cyan);font-size:12px;font-weight:800;letter-spacing:.09em;text-transform:uppercase;padding:0 7px}
label{display:inline-flex;align-items:center;gap:6px;margin:5px 12px 5px 0;color:#c7d6e7;font-size:13px;white-space:nowrap}
input[type=number],select{background:#091626;color:var(--text);border:1px solid #344b65;border-radius:7px;padding:7px 8px;outline:none}
input[type=number]{width:82px}input:focus,select:focus{border-color:var(--cyan);box-shadow:0 0 0 2px #54d6c822}
input[type=checkbox]{accent-color:var(--cyan);width:15px;height:15px}
button{background:linear-gradient(135deg,#20a995,#2584a8);color:#041b25;border:0;padding:9px 14px;margin:5px 6px 3px 0;font-size:13px;font-weight:750;border-radius:8px;cursor:pointer;box-shadow:0 5px 15px #0003;transition:transform .15s,filter .15s}
button:hover{filter:brightness(1.12);transform:translateY(-1px)}button:disabled{opacity:.4;cursor:not-allowed;transform:none}
button.g{background:#253b55;color:#dceafa;border:1px solid #3a5573;box-shadow:none}
#msg,#boxMsg{min-height:1.5em;color:var(--amber);font-size:12px}
#prediction{padding:11px 12px;border-radius:9px;background:#091a2a;border:1px solid #29435b;color:#e6f4ff;font-weight:700;margin:8px 0;font-size:14px}
#learnMsg{color:#a9bed3;font-size:12px;margin:8px 0}
small{display:block;color:var(--muted);font-size:11px;line-height:1.5;margin-top:8px}
code{display:block;word-break:break-all;color:#a9bed3;font-size:11px;background:#081321;border-radius:7px;padding:9px;margin-top:5px}
#ratio{color:var(--muted);margin-left:5px}
#saveBox{margin-top:4px}
@media(max-width:900px){.wrap{grid-template-columns:1fr}.pic{position:static}.ctl{max-width:none}}
@media(max-width:520px){.topbar{padding:16px}.wrap{padding:12px;gap:12px}.pic,.ctl{padding:13px;border-radius:14px}fieldset{padding:11px}.brand h1{font-size:17px}.pic img{min-height:170px}}
</style>
<body><header class=topbar><div class=brand><div class=brand-mark>A</div><div><h1>AED Camera Studio</h1><p>Live camera setup / ZOLL window learning / local-only training</p></div></div></header><div class=wrap>
<div class=pic><div id=st>Starting...</div><div class=frame id=frame><img id=im alt="live picture"><div class=detect-box id=detectBox title="Drag to move; drag yellow corner to resize"></div></div><br><p class=roi-help>Yellow square = AED status-window detection area. Drag inside to move; drag the yellow corner to resize.</p><button id=saveBox>Save detection square</button><span id=boxMsg></span><br>
<a style="color:#8cf" href="/snap.jpg" download="aed_snapshot.jpg">Save one photo</a>
<p><small>Command:</small><br><code id=cmd></code></p></div>
<div class=ctl>
<fieldset><legend>ZOLL learning mode</legend>
<label><input type=checkbox id=autoDetect> Auto-detect every 2 seconds</label>
<div id=prediction>Model: not checked yet</div>
<button id=checkNow class=g>Check now</button>
<button id=acceptGuess disabled>Correct - save this guess</button><br>
<label>Actual window shows:
<select id=actualLabel><option value=tick>Green tick</option><option value=x>Red cross</option><option value=blank>Neither / blank</option></select></label>
<button id=saveActual>Save correction / teach model</button>
<div id=learnMsg>Training examples stay on this Pi. The model needs at least 5 examples of two or more labels before it can train.</div>
<small>Experimental camera interpretation only - it does not verify AED readiness. Always follow the AED manufacturer-prescribed checks.</small>
</fieldset>
<fieldset><legend>Size</legend>
<select id=preset><option value="">Presets (width x height)</option>
<option>320x240</option><option>640x480</option><option>800x600</option><option>1024x768</option>
<option>640x360</option><option>1280x720</option><option>1920x1080</option><option>1640x1232</option><option>3280x2464</option></select>
<br><label>Width <input type=number id=width></label><label>Height <input type=number id=height></label>
<small id=ratio></small><br>
<label>Frames/s <input type=number id=fps></label><label>JPEG quality <input type=number id=quality></label></fieldset>
<fieldset><legend>Light</legend>
<label>EV <input type=number step=0.1 id=ev></label><label>Shutter us (0 auto) <input type=number id=shutter></label>
<label>Gain (0 auto) <input type=number step=0.5 id=gain></label><br>
<label>Brightness <input type=number step=0.1 id=brightness></label><label>Contrast <input type=number step=0.1 id=contrast></label>
<label>Saturation <input type=number step=0.1 id=saturation></label><label>Sharpness <input type=number step=0.1 id=sharpness></label></fieldset>
<fieldset><legend>Colour and quality</legend>
<label>White balance <select id=awb></select></label><label>Noise reduction <select id=denoise></select></label><br>
<label>Metering <select id=metering></select></label><label>Exposure <select id=exposure></select></label></fieldset>
<fieldset><legend>Flip and zoom</legend>
<label><input type=checkbox id=hflip> Flip left-right</label><label><input type=checkbox id=vflip> Flip up-down</label><br>
<small>Zoom box (0 to 1): </small><label>x <input type=number step=0.05 id=roi_x></label><label>y <input type=number step=0.05 id=roi_y></label>
<label>w <input type=number step=0.05 id=roi_w></label><label>h <input type=number step=0.05 id=roi_h></label></fieldset>
<fieldset><legend>Focus (only cameras with autofocus)</legend>
<label>Mode <select id=af></select></label><label>Lens position <input type=number step=0.5 id=lens></label></fieldset>
<button id=apply>Apply</button><button class=g id=reset>Defaults</button>
<button class=g id=save>Use these settings in the monitor</button>
<div id=msg></div></div></div>
<script>
const $=id=>document.getElementById(id),F=['width','height','fps','quality','ev','shutter','gain','brightness','contrast','saturation','sharpness','roi_x','roi_y','roi_w','roi_h','lens'],
S=['awb','denoise','metering','exposure','af'],C=['hflip','vflip'],H={'Content-Type':'application/json','X-AED':'1'};
function fill(p){F.forEach(k=>$(k).value=p[k]);S.forEach(k=>$(k).value=p[k]);C.forEach(k=>$(k).checked=!!p[k]);ratio()}
function read(){const o={};F.forEach(k=>o[k]=$(k).value);S.forEach(k=>o[k]=$(k).value);C.forEach(k=>o[k]=$(k).checked);return o}
function ratio(){const w=+$('width').value,h=+$('height').value;if(w&&h){const g=(a,b)=>b?g(b,a%b):a,d=g(w,h);$('ratio').textContent=' ratio '+(w/d)+':'+(h/d)+' ('+(w/h).toFixed(2)+')'}}
$('width').oninput=$('height').oninput=ratio;
$('preset').onchange=e=>{if(e.target.value){const[a,b]=e.target.value.split('x');$('width').value=a;$('height').value=b;ratio()}};
function reload(){$('im').src='/stream?t='+Date.now()}
async function post(url,body){const r=await fetch(url,{method:'POST',headers:H,body:JSON.stringify(body||{})});return r.json()}
$('apply').onclick=async()=>{$('msg').textContent='Restarting the camera...';const j=await post('/api/params',read());
 $('msg').textContent=j.error?j.error:'Applied.';reload()};
$('reset').onclick=async()=>{$('msg').textContent='Restarting the camera...';const j=await post('/api/params',{reset:true});
 $('msg').textContent=j.error||'Defaults applied.';if(j.params)fill(j.params);reload()};
$('save').onclick=async()=>{const j=await post('/api/save',read());$('msg').textContent=j.error?j.error:'Saved ('+j.result+'). Now start or restart the monitor: sudo systemctl start aed-monitor'};
let detect={x:.4,y:.3,w:.2,h:.2},drag=null;
function drawBox(){const b=$('detectBox');b.style.left=(detect.x*100)+'%';b.style.top=(detect.y*100)+'%';b.style.width=(detect.w*100)+'%';b.style.height=(detect.h*100)+'%'}
function point(e){const r=$('im').getBoundingClientRect();return {x:Math.max(0,Math.min(1,(e.clientX-r.left)/r.width)),y:Math.max(0,Math.min(1,(e.clientY-r.top)/r.height))}}
$('detectBox').addEventListener('pointerdown',e=>{e.preventDefault();const p=point(e),b=$('detectBox').getBoundingClientRect();const resize=e.clientX>b.right-22&&e.clientY>b.bottom-22;drag={resize,dx:p.x-detect.x,dy:p.y-detect.y};$('detectBox').setPointerCapture(e.pointerId)});
$('detectBox').addEventListener('pointermove',e=>{if(!drag)return;const p=point(e);if(drag.resize){detect.w=Math.max(.05,Math.min(1-detect.x,p.x-detect.x));detect.h=Math.max(.05,Math.min(1-detect.y,p.y-detect.y))}else{detect.x=Math.max(0,Math.min(1-detect.w,p.x-drag.dx));detect.y=Math.max(0,Math.min(1-detect.h,p.y-drag.dy))}drawBox()});
$('detectBox').addEventListener('pointerup',()=>drag=null);$('detectBox').addEventListener('pointercancel',()=>drag=null);
$('saveBox').onclick=async()=>{const j=await post('/api/box',detect);$('boxMsg').textContent=j.error||' Saved for ZOLL training.'};
let lastPrediction=null,predicting=false;
function showPrediction(j){lastPrediction=j;const names={tick:'GREEN TICK',x:'RED CROSS',blank:'BLANK / NEITHER',unclear:'UNCERTAIN'};$('prediction').textContent=j.error?'Model: '+j.error:'Model: '+(names[j.label]||j.label)+' | confidence '+j.confidence;$('acceptGuess').disabled=!['tick','x','blank'].includes(j.label)}
async function predict(){if(predicting)return;predicting=true;try{showPrediction(await(await fetch('/api/predict')).json())}catch(e){$('prediction').textContent='Prediction unavailable: '+e}finally{predicting=false}}
async function teach(label){$('learnMsg').textContent='Saving labelled photo...';try{const j=await post('/api/teach',{label});if(j.error){$('learnMsg').textContent=j.error;return}$('learnMsg').textContent='Saved '+label+' example. Counts: '+JSON.stringify(j.counts)+'. '+j.message;if(j.trained)await predict()}catch(e){$('learnMsg').textContent='Could not save: '+e}}
$('checkNow').onclick=predict;
$('acceptGuess').onclick=()=>{if(lastPrediction&&['tick','x','blank'].includes(lastPrediction.label))teach(lastPrediction.label)};
$('saveActual').onclick=()=>teach($('actualLabel').value);
$('autoDetect').onchange=()=>{if($('autoDetect').checked)predict()};
setInterval(()=>{if($('autoDetect').checked)predict()},2500);
async function tick(){try{const i=await(await fetch('/info')).json();
 $('st').textContent=(i.alive?'Live  |  ':'CAMERA STOPPED  |  ')+i.fps+' fps  |  '+i.params.width+'x'+i.params.height+'  |  '+i.kb+' KB/picture  |  stops in '+i.left+' min'+(i.error?'  |  '+i.error:'');
 $('cmd').textContent=i.cmd}catch(e){$('st').textContent='Stopped.'}}
(async()=>{try{const b=await(await fetch('/api/box')).json();if(b.box&&b.box.length===4)detect={x:b.box[0],y:b.box[1],w:b.box[2],h:b.box[3]}}catch(e){}drawBox();const m=await(await fetch('/api/choices')).json();
 for(const k of S){$(k).innerHTML=m[k].map(v=>'<option>'+v+'</option>').join('')}
 const i=await(await fetch('/info')).json();fill(i.params);reload();tick();setInterval(tick,2000)})();
</script>"""


def _read_box():
    path = os.path.join(HERE, "data", "zoll", "box.json")
    try:
        with open(path) as f:
            box = json.load(f).get("box")
        if isinstance(box, list) and len(box) == 4:
            return box
    except (OSError, ValueError):
        pass
    return [0.4, 0.3, 0.2, 0.2]


def make_handler(state, password):
    expected = base64.b64encode(b"x:" + password.encode()).decode()
    defaults = default_params()

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def setup(self):
            super().setup()
            self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        def _ok(self):
            h = self.headers.get("Authorization", "")
            given = ""
            if h.startswith("Basic "):
                try:                              # any user name, only the password counts
                    given = base64.b64encode(
                        b"x:" + base64.b64decode(h[6:]).decode("utf-8", "replace").split(":", 1)[1].encode()).decode()
                except (ValueError, IndexError):
                    given = ""
            if hmac.compare_digest(given, expected):
                return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="AED camera test"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False

        def do_GET(self):
            try:
                if not self._ok():
                    return
                p = self.path.split("?")[0]
                if p == "/":
                    self._send(200, "text/html; charset=utf-8", PAGE)
                elif p == "/info":
                    self._json(info(state))
                elif p == "/api/choices":
                    self._json(CHOICES)
                elif p == "/api/box":
                    self._json({"box": _read_box()})
                elif p == "/api/predict":
                    self._json(self._predict())
                elif p == "/snap.jpg":
                    cam = state.cam
                    with cam.cond:
                        cam.cond.wait_for(lambda: cam.frame is not None, 5)
                        jpg = cam.frame
                    if jpg is None:
                        self._send(503, "text/plain", b"no picture yet")
                    else:
                        self._send(200, "image/jpeg", jpg)
                elif p == "/stream":
                    self._stream()
                else:
                    self._send(404, "text/plain", b"not found")
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass

        def do_POST(self):
            try:
                if not self._ok():
                    return
                if self.headers.get("X-AED") != "1":
                    self._send(403, "text/plain", b"forbidden")
                    return
                n = int(self.headers.get("Content-Length", "0") or 0)
                try:
                    raw = json.loads(self.rfile.read(min(n, 20000)) or b"{}")
                    if not isinstance(raw, dict):
                        raise ValueError
                except ValueError:
                    self._json({"error": "bad request"})
                    return
                if self.path == "/api/teach":
                    label = raw.get("label")
                    if label not in ("tick", "x", "blank"):
                        self._json({"error": "Choose tick, x, or blank."})
                        return
                    self._json(self._teach(label))
                elif self.path == "/api/box":
                    try:
                        vals = [float(raw[k]) for k in ("x", "y", "w", "h")]
                        x, y, w, h = vals
                        if not (0 <= x <= 1 and 0 <= y <= 1 and 0.05 <= w <= 1 and 0.05 <= h <= 1 and x + w <= 1 and y + h <= 1):
                            raise ValueError
                        folder = os.path.join(HERE, "data", "zoll")
                        os.makedirs(folder, exist_ok=True)
                        path = os.path.join(folder, "box.json")
                        old = {}
                        try:
                            with open(path) as f:
                                old = json.load(f)
                        except (OSError, ValueError):
                            pass
                        old.update({"box": vals, "how": "adjusted in live camera preview", "time": time.strftime("%Y-%m-%d %H:%M:%S")})
                        tmp = path + ".tmp"
                        with open(tmp, "w") as f:
                            json.dump(old, f, indent=2)
                        os.replace(tmp, path)
                        self._json({"ok": True})
                    except (KeyError, TypeError, ValueError):
                        self._json({"error": "Invalid square. Keep it inside the picture and at least 5% wide and high."})
                elif self.path == "/api/params":
                    if raw.get("reset"):
                        p, err = dict(defaults), None
                    else:
                        p, err = clean(raw, state.cam.params)
                    if err:
                        self._json({"error": err})
                        return
                    cam = state.apply(p)
                    self._json({"params": cam.params, "error": "" if cam.alive() else
                                "The camera did not start with these values. " + (cam.err or "Try smaller values.")})
                elif self.path == "/api/save":
                    p, err = clean(raw, state.cam.params)
                    self._json({"error": err} if err else {"result": save_to_monitor(p)})
                else:
                    self._send(404, "text/plain", b"not found")
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass

        def _current_crop(self):
            if Image is None or features is None:
                raise RuntimeError("Install Pillow and numpy: sudo apt install -y python3-pil python3-numpy")
            cam = state.cam
            with cam.cond:
                jpg = cam.frame
            if jpg is None:
                raise RuntimeError("No camera picture is available yet.")
            with Image.open(io.BytesIO(jpg)) as im:
                picture = im.convert("RGB")
            return picture.crop(box_pixels(_read_box(), picture.size))

        def _predict(self):
            if Image is None or features is None:
                return {"error": "Pillow/numpy or zollwindow.py is unavailable."}
            try:
                with open(MODEL_PATH) as f:
                    model = json.load(f)
                if not valid_model(model):
                    return {"error": "No trained model yet. Save examples, then collect at least 5 per label."}
                lab, confidence = classify(model, features(self._current_crop()))
                return {"label": lab, "confidence": confidence}
            except (OSError, ValueError, RuntimeError, KeyError, TypeError) as e:
                return {"error": str(e)}

        def _teach(self, label):
            try:
                crop = self._current_crop()
                folder = os.path.join(TRAIN_DIR, label)
                os.makedirs(folder, exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S") + "-%03d" % (int(time.time() * 1000) % 1000)
                crop.save(os.path.join(folder, stamp + ".png"))
                counts = {}
                for lab in ("tick", "x", "blank"):
                    d = os.path.join(TRAIN_DIR, lab)
                    counts[lab] = len([n for n in os.listdir(d) if n.lower().endswith(".png")]) if os.path.isdir(d) else 0
                if sum(1 for n in counts.values() if n >= 5) < 2:
                    return {"ok": True, "counts": counts, "message": "Need at least 5 saved examples in each of at least two labels before retraining."}
                fit = subprocess.run([sys.executable, os.path.join(HERE, "zolltrain.py"), "fit"], capture_output=True, text=True, timeout=90)
                if fit.returncode:
                    return {"ok": True, "counts": counts, "message": "Photo saved; retraining did not complete: " + (fit.stderr or fit.stdout)[-900:]}
                return {"ok": True, "trained": True, "counts": counts, "message": "Model retrained successfully from the saved examples."}
            except (OSError, RuntimeError, subprocess.SubprocessError) as e:
                return {"error": str(e)}

        def _json(self, obj):
            self._send(200, "application/json", json.dumps(obj).encode())

        def _send(self, code, ctype, body):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _stream(self):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            cam, last = state.cam, 0
            while time.time() < state.end_time:
                with cam.cond:
                    cam.cond.wait_for(lambda: cam.seq != last or not cam.alive(), 5)
                    jpg, last = cam.frame, cam.seq
                if jpg is None or cam is not state.cam:
                    break                             # camera restarted: the page reconnects
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpg)
                                 + jpg + b"\r\n")        # one write per picture (no 40 ms delay)
    return H


def addresses():
    out = []
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=5).stdout.split()
    except (OSError, subprocess.SubprocessError):
        pass
    return [a for a in out if ":" not in a]


def main():
    ap = argparse.ArgumentParser(description="Live camera test with full control (nothing else runs)")
    ap.add_argument("minutes", nargs="?", type=float, default=15, help="stop after this many minutes (default 15)")
    ap.add_argument("--port", type=int, default=8081)
    a = ap.parse_args()

    try:
        busy = subprocess.run(["systemctl", "is-active", "--quiet", "aed-monitor"]).returncode == 0
    except FileNotFoundError:
        busy = False
    if busy:
        sys.exit("The monitor is using the camera. Stop it first:\n"
                 "  sudo systemctl stop aed-monitor\n"
                 "and start it again afterwards:\n"
                 "  sudo systemctl start aed-monitor")

    end_time = time.time() + a.minutes * 60
    try:
        state = State(default_params(), end_time)
    except FileNotFoundError:
        sys.exit("rpicam-vid is not installed (sudo apt install -y rpicam-apps).")
    time.sleep(3)
    if not state.cam.alive():
        sys.exit("The camera did not start. Check the ribbon cable: rpicam-hello --list-cameras\n" + state.cam.err)

    password = secrets.token_urlsafe(6)
    srv = http.server.ThreadingHTTPServer(("0.0.0.0", a.port), make_handler(state, password))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    print("Live camera test for %g minutes. Open one of:" % a.minutes)
    print("  http://%s:%d" % (socket.gethostname(), a.port))
    for ip in addresses():
        print("  http://%s:%d" % (ip, a.port))
    print("User name: anything.  Password: %s" % password)
    print("Press Ctrl+C to stop. Afterwards: sudo systemctl start aed-monitor")
    try:
        while time.time() < end_time:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
        state.cam.stop()
    print("Stopped. Start the monitor again:  sudo systemctl start aed-monitor")


if __name__ == "__main__":
    main()
