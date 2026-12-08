# AED Monitor: command rulebook

Where a command runs:
- **PI** = on the Raspberry Pi (prompt `sumit@aedpi`)
- **PC** = on the Windows laptop (PowerShell, prompt `PS C:\Users\...>`)

## Golden rules

1. **Never use `sudo poweroff` when you are logged in from far away.** A Pi that is shut down cannot be switched on again without someone unplugging and replugging its power. Remotely use `sudo reboot` (it comes back by itself in about 3 minutes). Use `sudo poweroff` only when a person is at the Pi: wait for the green light to stop, then unplug. Never pull the plug while it runs (this damaged the Wi-Fi settings once).
2. Keep only one Wi-Fi called "Nope" switched on at a time (phone hotspot or laptop hotspot, not both).
3. The dashboard is off until you ask for it (`--dashboard`).
4. The Pi login password (ssh, sudo) and the dashboard password are two different passwords.
5. One step at a time: wait for a command to finish before the next one.

## 1. Log in to the Pi (PC)

| What | Command |
|---|---|
| From anywhere (Tailscale on) | `ssh sumit@aedpi` |
| Same network, by address | `ssh sumit@<IP>` |
| Find the Pi's current address | `ping aedpi.local` |
| Warning "REMOTE HOST IDENTIFICATION HAS CHANGED" | `ssh-keygen -R <IP>` then ssh again |
| Leave the Pi | `exit` |

## 2. Dashboard (PI)

| What | Command |
|---|---|
| On for 30 minutes (prints address + password) | `python3 ~/aed-monitor/aedmon.py --dashboard` |
| On for N minutes | `python3 ~/aed-monitor/aedmon.py --dashboard 60` |
| On until switched off (survives restart) | `python3 ~/aed-monitor/aedmon.py --dashboard always` |
| Off now | `python3 ~/aed-monitor/aedmon.py --dashboard off` |
| Show the dashboard password | `python3 ~/aed-monitor/aedmon.py --show-password` |

Open `http://aedpi:8080` in Chrome (any user name + the dashboard password). The live camera picture stays off until you press "Show live camera".

Inside the dashboard: **Trends** (history charts), **System** (health checks, CPU, memory, Wi-Fi), **Download report** (one file for support) and **Keep on / Dashboard off** buttons in the header.

## 3. Monitor service (PI)

| What | Command |
|---|---|
| Is it running? | `systemctl is-active aed-monitor` |
| Status | `systemctl status aed-monitor` |
| Restart / stop / start | `sudo systemctl restart aed-monitor` / `stop` / `start` |
| Version and camera in use | `grep -a -E "AED Monitor\|camera:" ~/aed-monitor/data/aedmon.log \| tail -3` |
| Last log lines | `tail -30 ~/aed-monitor/data/aedmon.log` |
| System log of the monitor | `journalctl -u aed-monitor --no-pager -n 40` |

## 4. Update (PI)

| What | Command |
|---|---|
| Install the newest version | `cd ~/aed-monitor && python3 aedmon.py --update && sudo systemctl restart aed-monitor` |
| Go back one version | `cd ~/aed-monitor && python3 aedmon.py --rollback && sudo systemctl restart aed-monitor` |

After a restart wait about 2 minutes (the monitor waits for Wi-Fi, then 30 seconds).

## 5. Health check (PI)

| What | Command |
|---|---|
| CPU load (1 core: below 1 good, above 2 overloaded) | `uptime; top -b -n 1 \| head -12` |
| Fairer CPU reading (5 s) | `top -b -n 2 -d 5 \| awk '/^top -/{n++} n==2' \| head -12` |
| Memory | `free -m` |
| Disk | `df -h / ; du -sh ~/aed-monitor/data` |
| Power problems (0x0 = fine) | `vcgencmd get_throttled` |
| Temperature | `vcgencmd measure_temp` |
| Camera detected? | `rpicam-hello --list-cameras` |
| Camera program running? | `pgrep -a rpicam` |

## 6. Wi-Fi (PI)

| What | Command |
|---|---|
| Connected? Which network? | `nmcli dev; nmcli -t -f NAME,DEVICE con show --active` |
| Pi's IP address | `hostname -I` |
| Networks the Pi can see | `nmcli -f SSID,CHAN,SIGNAL,SECURITY dev wifi list` |
| Networks the Pi knows | `nmcli -t -f NAME,TYPE,AUTOCONNECT con show` |
| Join a network | `sudo nmcli dev wifi connect "NAME" password "PASSWORD"` |
| Retry forever + no power saving | `sudo nmcli --wait 180 con modify <connection-name> connection.autoconnect-retries 0 802-11-wireless.powersave 2` |
| Wi-Fi chip crashed before? | `journalctl -k -b -1 --no-pager \| grep -i brcmf \| tail -10` |
| Watchdog timer (reboots the Pi if the chip crashes) | `systemctl list-timers wifi-watchdog --no-pager` |
| What the watchdog did | `journalctl -t wifi-watchdog --no-pager \| tail` |

The system log is kept across restarts: add `-b -1` to `journalctl` to read the previous start.

## 7. Wi-Fi setup mode (PI)

If the Pi has no Wi-Fi for 3 minutes it opens its own network `AED-Setup-aedpi`. Join it with a phone, open `http://10.42.0.1`, pick the site's Wi-Fi, type the password, press Connect.

| What | Command |
|---|---|
| Running? | `systemctl is-active aed-setup` |
| Password of the setup network | `sudo python3 ~/aed-monitor/aed_setup.py --show-password` |
| What it did | `journalctl -u aed-setup --no-pager \| tail -30` |
| (Re)install | `sudo python3 ~/aed-monitor/aed_setup.py --install` |

## 8. Remote access: Tailscale (PI)

| What | Command |
|---|---|
| Status | `tailscale status` |
| The Pi's Tailscale address | `tailscale ip -4` |
| Log in again | `sudo tailscale up --hostname=aedpi` |

Turn Tailscale on at the laptop too (same account), then use `ssh sumit@aedpi`.

### Encrypted dashboard (HTTPS through Tailscale) (PI)
By default the dashboard is plain HTTP on the whole network. To make it reachable only through Tailscale, encrypted:

| What | Command |
|---|---|
| Switch on (needs "Enable HTTPS" once in the Tailscale admin page, DNS) | `./secure-access.sh on` |
| Show what is set | `./secure-access.sh status` |
| Back to plain HTTP on the local network | `./secure-access.sh off` |

After `on`, open the `https://<name>.<tailnet>.ts.net` address it prints, from a device with Tailscale on. `http://aedpi:8080` stops working until you run `off`.

## 9. Power (PI)

| What | Command |
|---|---|
| Switch off safely (only with someone on site to switch it on again) | `sudo poweroff` |
| Restart (safe to do remotely) | `sudo reboot` |
| **Power guard ON** (poweroff / halt do nothing, only reboot works): do this on every Pi that is not next to you | `sudo systemctl mask poweroff.target halt.target` |
| Check the guard | `systemctl is-enabled poweroff.target` (shows `masked` when on) |
| Real power-off, only with someone on site | `sudo systemctl unmask poweroff.target halt.target && sudo poweroff`, then run the mask command again after switching on |
| Boot without the desktop (saves ~150 MB RAM) | `sudo systemctl set-default multi-user.target && sudo reboot` |
| Desktop back | `sudo systemctl set-default graphical.target && sudo reboot` |

## 10. Microphone and beep log (PI)

| What | Command |
|---|---|
| Is the microphone seen? | `arecord -l` (ours: card 1, so `plughw:1,0`) |
| Set the gain (0-100%; 100% clips, 25% used) | `amixer -c 1 sset 'Mic' 25%` |
| Loudness test (5 s; run quiet; stop the monitor first, it holds the microphone) | `sudo systemctl stop aed-monitor` then `arecord -q -D plughw:1,0 -f S16_LE -r 16000 -c 1 -d 5 -t raw \| python3 -c "import sys,struct,math;d=sys.stdin.buffer.read();x=struct.unpack('<%dh'%(len(d)//2),d);print('rms',round(math.sqrt(sum(v*v for v in x)/len(x))),'peak',max(abs(v) for v in x))"` then `sudo systemctl start aed-monitor` |
| Beeps heard so far | `grep -a "beep:" ~/aed-monitor/data/aedmon.log \| tail -20` |
| Beep log as a file (open on the laptop) | `http://aedpi:8080/api/beeps.csv` (dashboard must be on) |
| Microphone problems | `grep -a "Microphone" ~/aed-monitor/data/aedmon.log \| tail -5` |

**Chirp check, 2 minutes (PI).** Hold the microphone next to the AED. The monitor stops for 2 minutes and starts again. It prints the loud events with their gaps (a real chirp: about every 10 s, pitch rising from about 2100 to 3200 Hz):

```bash
sudo systemctl stop aed-monitor
arecord -q -D plughw:1,0 -f S16_LE -r 8000 -c 1 -d 120 -t raw | python3 -c "
import sys,numpy as np
x=np.frombuffer(sys.stdin.buffer.read(),dtype='<i2').astype(float)
n=400;h=np.hanning(n);rows=[]
for j,i in enumerate(range(0,len(x)-n,n)):
    w=x[i:i+n]-x[i:i+n].mean();rms=np.sqrt((w*w).mean())
    sp=np.abs(np.fft.rfft(w*h))**2;k=int(np.argmax(sp[90:176]))+90
    rows.append((j*0.05,rms,k*8000/n))
med=float(np.median([r[1] for r in rows]));thr=3*med
print('median rms',round(med),'| loud = above',round(thr))
ev=[];cur=None
for t,a,f in rows:
    if a>=thr:
        if cur and t-cur[1]<=0.25: cur[1]=t; cur[2]=max(cur[2],a); cur[3].append(f)
        else:
            cur=[t,t,a,[f]]; ev.append(cur)
prev=None
for s,e,a,fs in ev:
    print('at %6.2f s  length %.2f s  rms %6d  pitch %s Hz  gap %s'%(s,e-s+0.05,a,'->'.join(str(int(v)) for v in (fs[0],fs[-1])),'-' if prev is None else '%.1f s'%(s-prev)))
    prev=s
print(len(ev),'loud events in',round(len(x)/8000),'s')
"
sudo systemctl start aed-monitor
```

Noise only (5 s, monitor stopped first): `arecord -q -D plughw:1,0 -f S16_LE -r 8000 -c 1 -d 5 -t raw | python3 -c "import sys,numpy as np;x=np.frombuffer(sys.stdin.buffer.read(),dtype='<i2').astype(float);x-=x.mean();print('rms',round(float(np.sqrt((x*x).mean()))),'peak',int(abs(x).max()))"`

Gain and save: `amixer -c 1 sset 'Mic' 25% | tail -1; sudo alsactl store` (25% is the calibrated gain; 0% gives noise about 1200 but a weaker chirp; 100% clips). "Invalid card number 1" = the adapter is not seen: check the plug and `arecord -l; lsusb`.

**Chirp settings on the Pi (PI).** Our calibrated values (same as Settings > Sound):

```bash
cd ~/aed-monitor && python3 - <<'EOF'
import json
p="aedmon_config.json"
c=json.load(open(p))
c["audio"].update({"enabled":True,"device":"plughw:1,0","freq_min":1800,"freq_max":3150,"snr":6,"sweep":300,"loud_x":1.5,"max_len":0.4})
json.dump(c,open(p,"w"),indent=2)
print(c["audio"])
EOF
sudo systemctl restart aed-monitor
```

`snr` = how far a tone must stand above the noise (lower = more sensitive, more false beeps); `sweep` = it must rise by this many Hz (0 = off); `loud_x` = it must be this many times louder than the noise floor; `max_len` = longest beep in seconds. These values come from `beepcal.py` on our AED (chirp 2120 to 2760 Hz, 0.1 to 0.15 s, every 10 s, 2.5 to 4 times the noise).

Our AED chirp (measured with beepcal.py): about 0.1 to 0.15 s, rising 2120 to 2760 Hz, every 10.0 s in bursts, then a long silence.
Quiet room should read rms under 300; ours reads in the thousands (electrical noise of the adapter),
so keep the microphone a few centimetres from the AED beeper.

## 10d2. Live beep watch (PI)

`beepwatch.py` listens for hours and prints one line every 10 seconds (noise level, loudest peak, loudest pitch), every sound event with a verdict (BEEP, or why it is not one), the gap between beeps, and a summary when you stop (Ctrl+C at any time). It changes no setting. Use it next to the AED to see which sounds are real beeps and which are false.

| What | Command |
|---|---|
| Free the microphone | `sudo systemctl stop aed-monitor` |
| Listen for 2 hours (Ctrl+C stops earlier) | `python3 ~/aed-monitor/beepwatch.py` |
| Listen for N minutes (0 = until you stop it) | `python3 ~/aed-monitor/beepwatch.py 60` |
| Other sound device | `python3 ~/aed-monitor/beepwatch.py --device plughw:CARD=sndrpigooglevoi,DEV=0` |
| Analyse a recording (8 kHz, 16-bit mono .raw or WAV) | `python3 ~/aed-monitor/beepwatch.py --file sound.raw` |
| Summary so far, without stopping the run | `python3 ~/aed-monitor/beepwatch.py --report` |
| Same summary, judged again with another `min_rms` (e.g. 15), with the list of beeps and their gaps | `python3 ~/aed-monitor/beepwatch.py --report --min-rms 15` |
| Start the monitor again | `sudo systemctl start aed-monitor` |

Files go to `~/aed-monitor/data/beepwatch_<time>.log` (the screen text), `_events.csv` and `_10s.csv`, and **one line per second** to `~/aed-monitor/data/beepsec/beepsec_<date>.csv` (a new file every day, files older than `--keep-days`, default 7, are deleted by itself; if the microphone drops out it is reopened every 5 seconds and the line says `MIC_LOST`). Background run: `nohup python3 ~/aed-monitor/beepwatch.py 0 --quiet > /dev/null 2>&1 &`, watch it with `tail -f ~/aed-monitor/data/beepsec/beepsec_$(date +%F).csv`, stop it with `pkill -INT -f beepwatch.py` (the summary is written to the `.log`). It runs at low priority so it never slows the monitor. The summary shows the beep length, pitch and loudness, the gaps between beeps (the AED rhythm is about 10 s), and a rhythm check: a beep with a neighbour 9 to 11 s away is likely real, a lone one is likely false.

## 10e. Beep calibration (PI)

Measures the real AED beep (pitch, length, loudness, rhythm) and proposes the detector settings. One line at a time:

| Step | Command |
|---|---|
| 1. Free the microphone | `sudo systemctl stop aed-monitor` |
| 2. Gain about 25%, microphone a few cm from the AED beeper | `amixer -c 1 sset 'Mic' 25% \| tail -1` |
| 3. Listen (default 3 minutes; minutes as a number, e.g. 2 hours = `120`). Type `stop` + Enter (or Ctrl+C) to stop earlier and get the report up to that moment | `python3 ~/aed-monitor/beepcal.py 120` |
| 4. Save the proposed settings: add `--write` to step 3 (it listens again), or save the sound with `--keep` and later run `--file <sound file> --write` | `python3 ~/aed-monitor/beepcal.py 3 --write` |
| 5. Start the monitor again | `sudo systemctl start aed-monitor` |
| Analyse an existing WAV recording instead of listening | `python3 ~/aed-monitor/beepcal.py --file ~/aed-audio/FILE.wav` |

It prints the beep it found (interval, length, pitch start -> end, loudness above noise), the proposed settings (frequency band,
strength, rise, loudness, longest beep) and the expected false beeps per hour. It also prints a timeline of the beeping bursts (clock times, number of beeps, interval) and the quiet periods between them.
The event list is saved in `~/aed-monitor/data/beepcal_*.csv`. Above 20 minutes it records at 8 kHz (about 58 MB per hour in `data/`, deleted afterwards unless `--keep`).
"No regular beep found" means the AED was silent during the recording or the microphone is too far away.

## 10f. Beep report: bursts and missed beeps (PI)

Reads the beep log and shows, per burst, how many beeps were logged and how many were missed (a gap of 20 s or 30 s where the beat is 10 s).
Beeps missed at the start or end of a burst are an estimate (it assumes every burst is as long as the longest).

| What | Command |
|---|---|
| Last 2 days | `python3 ~/aed-monitor/beepreport.py` |
| Last 7 days, and save a CSV file in `data/` | `python3 ~/aed-monitor/beepreport.py --days 7 --csv` |

## 10a. Camera size and settings in the config file (PI)

| What | Command |
|---|---|
| Picture size 320x240 (about 4 times less CPU; then press Auto-find in the dashboard) | `cd ~/aed-monitor && python3 -c "import json;p='aedmon_config.json';c=json.load(open(p));c['camera'].update({'width':320,'height':240});json.dump(c,open(p,'w'),indent=2);print(c['camera'])" && sudo systemctl restart aed-monitor` |
| Back to 640x480 | same, with `640` and `480` |
| Show the audio settings | `python3 -c "import json;print(json.load(open('$HOME/aed-monitor/aedmon_config.json'))['audio'])"` |

## 10d. Live camera test with full control (PI)

Shows the live picture with a control panel (width, height, ratio, fps, quality, EV, shutter, gain, brightness, contrast,
saturation, sharpness, white balance, noise reduction, metering, exposure, flip, zoom box, focus). Nothing else runs.

| What | Command |
|---|---|
| 1. Free the camera (only one program can use it) | `sudo systemctl stop aed-monitor` |
| 2. Start the test (15 minutes; `python3 ~/aed-monitor/camtest.py 30` for 30) | `python3 ~/aed-monitor/camtest.py` |
| 3. Open the address it prints (port 8081), any user name + the printed password | `http://aedpi:8081` |
| 4. Stop early | `Ctrl+C` |
| 5. Start the monitor again | `sudo systemctl start aed-monitor` |

In the page: **Apply** restarts the camera with the new values (about 3 s), **Defaults** goes back, **Use these settings in the
monitor** saves width, height, fps, EV, shutter and flip into `aedmon_config.json` (then restart the monitor).
A big picture or high fps is heavy for the Pi Zero W; if the camera does not start, press Defaults.

## 10b. WhatsApp / alerts test (PI)

Status of the WhatsApp channel (does not print the key):

```bash
python3 -c "
import json;w=json.load(open('$HOME/aed-monitor/aedmon_config.json'))['alerts']['whatsapp']
print('enabled:',w.get('enabled'),'| phone:',str(w.get('phone'))[:4]+'****','| key set:',bool(w.get('apikey')))"
```

Send one test message through CallMeBot and print its answer (the monitor logs "sent" when CallMeBot accepts the request, even if WhatsApp never delivers it):

```bash
python3 - <<'EOF'
import json,urllib.request,urllib.parse,re,os
w=json.load(open(os.path.expanduser('~/aed-monitor/aedmon_config.json')))['alerts']['whatsapp']
q=urllib.parse.urlencode({"phone":w["phone"],"text":"AED monitor test","apikey":w["apikey"]})
try:
    r=urllib.request.urlopen("https://api.callmebot.com/whatsapp.php?"+q,timeout=30)
    print("HTTP",r.status);print(re.sub(r"<[^>]+>"," ",r.read().decode(errors="replace")).strip()[:400])
except Exception as e:
    print("ERROR",e)
EOF
```

The WhatsApp channel is built for CallMeBot only. Anantya AI is not connected yet (their API instructions are needed: sending address, login method, template format).

## 10c. CPU load, quick guide (PI)

| What | Command |
|---|---|
| Load now | `uptime; top -b -n 1 \| head -12` |
| Dashboard off first (it adds load) | `python3 ~/aed-monitor/aedmon.py --dashboard off` |
| Monitor off / on (stops camera, microphone, alerts) | `sudo systemctl stop aed-monitor` / `sudo systemctl start aed-monitor` |
| Compare with the microphone off | set `"enabled": false` in `audio` (see 10a), restart, wait 3 minutes, measure |

Load below 1 is good, above 2 is overloaded on a 1-core Pi Zero W. A Pi Zero 2 W (4 cores, same camera cable) is the real fix: estimate 15 to 30% of its total capacity instead of 100%.

## 13a. New Pi automatically (PC, Windows PowerShell)

Full guide: `provision/README.md`. Order: write Raspberry Pi OS Lite (32-bit) to the drive, copy the kit, plug into the Pi, wait about 10 minutes.

| What | Command (PowerShell, folder `provision`) |
|---|---|
| Once: make your kit (keys, Wi-Fi, site) | `.\aed-kit.ps1 init` |
| For every new drive (after the base system is written) | `.\aed-kit.ps1 copy` |
| Same, naming the drive yourself | `.\aed-kit.ps1 copy -Drive E:` |
| Check the script for typing mistakes | `$t=$null;$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("$PWD\aed-kit.ps1",[ref]$t,[ref]$e); if($e.Count){$e}else{"syntax OK"}` |
| Test the first-start logic (any Linux or the Pi) | `bash tests/test_firstboot.sh` |
| See what the Pi would do, changing nothing (on the Pi) | `sudo bash /boot/firmware/aed-kit/aed-firstboot.sh --dry-run` |
| Result of a first start (on the PC, drive plugged in) | open `aed-kit\STATUS.txt` and `aed-kit\firstboot.log` on the drive |

## 13b. Door sensor (reed switch) (PI)

Wiring: one wire to pin 11 (GPIO17), the other to pin 9 (GND), normally-closed switch. Diagram: `docs/img/door_sensor_wiring.png`.

| What | Command |
|---|---|
| Test the switch (move the magnet near and away for 20 s) | `pinctrl set 17 ip pu; prev=""; for i in $(seq 40); do v=$(pinctrl get 17 \| grep -o -E "(hi\|lo)" \| head -1); if [ "$v" != "$prev" ]; then if [ "$v" = lo ]; then echo "$(date +%T) CLOSED"; else echo "$(date +%T) OPEN"; fi; prev=$v; fi; sleep 0.5; done; echo finished` |
| Switch the feature on (then restart) | `cd ~/aed-monitor && python3 -c "import json;p='aedmon_config.json';c=json.load(open(p));c.setdefault('door',{})['enabled']=True;json.dump(c,open(p,'w'),indent=2)" && sudo systemctl restart aed-monitor` |
| Or in the dashboard | Settings, Door sensor, tick "Door sensor fitted", Save |
| Run the logic tests (no Pi needed) | `python3 -m unittest tests.test_door -v` |

CLOSED (magnet near) and OPEN (magnet away) must alternate. A normally-open switch gives the opposite: tick "Normally-open switch" in the settings.

## 13c. Temperature and humidity sensor (PI)

Wiring: DHT22 `+` to pin 17, `OUT` to pin 15, `-` to pin 20 (picture: `docs/img/dht22-wiring.png`). SHT40 or SHT31: VIN pin 17, GND pin 20, SDA pin 3, SCL pin 5 (switch I2C on first: `sudo raspi-config nonint do_i2c 0`, reboot).

Bench test (stop the monitor first so two programs do not use the pin at once):
```
sudo systemctl stop aed-monitor
python3 climatetest.py dht22 --count 10
python3 climatetest.py sht4x
sudo systemctl start aed-monitor
```
Good output: `1. OK    temperature 27.4 C   humidity 48 %   dew point 15.7 C`. A DHT22 may fail now and then; the monitor retries by itself. Check the SHT40 is seen on the bus: `i2cdetect -y 1` (it shows 44).
Then switch it on in the dashboard: Settings, Climate sensor, sensor type, tick "Sensor fitted", Save. Details: `docs/climate-sensor.md`.

## 13c2. ZOLL AED Plus: teach the camera the tick (PI)

Guide: `docs/zoll-camera-training.md`. Add `--stop-monitor` before the step when the monitor runs.

| What | Command |
|---|---|
| Find the window (tick showing) | `python3 zolltrain.py --stop-monitor find` |
| Grow the box to the X (X showing) | `python3 zolltrain.py --stop-monitor find --colour red --add` |
| Collect close-ups | `python3 zolltrain.py --stop-monitor collect tick --minutes 10 --light day` (also `x`, `blank`) |
| Learn and test | `python3 zolltrain.py fit` |
| Read it live | `python3 zolltrain.py --stop-monitor live --minutes 10` |
| Pictures to the PC (PowerShell) | `scp sumit@aedpi:~/aed-monitor/data/zoll/find_* .` |

## 13d. ZOLL AED Plus data capture (PI)

Records camera, microphone, door, button and temperature for a ZOLL AED Plus test (nothing is judged or sent).
Full guide and test plan: `docs/zoll-capture.md`.

| What | Command |
|---|---|
| Record 30 min (stops and restarts the monitor) | `python3 zollcap.py --label ready --minutes 30 --stop-monitor` |
| Mark a moment (second SSH window) | `python3 zollcap.py --note "batteries out"` |
| Stop early | `python3 zollcap.py --stop` |
| Long run that survives logout | `sudo systemctl stop aed-monitor` then `nohup python3 zollcap.py --label site-week1 --hours 192 > data/zoll/site-week1.log 2>&1 &` |
| List captures / report again | `python3 zollcap.py --list` / `python3 zollcap.py --report data/zoll/<folder>` |
| Copy to the PC (PowerShell) | `scp -r sumit@aedpi-1:~/aed-monitor/data/zoll/<folder> .` |

## 14. Move to a new Pi: backup and restore (PI)

**Easy way (recommended): `backup.sh` and `restore.sh`.** The backup holds your settings (alert keys, dashboard password, camera box, calibration), the history database, snapshots, saved Wi-Fi networks and the boot config. It has passwords inside: keep it private, never put it in GitHub.

| What | Command |
|---|---|
| Make a backup on the Pi (kept in `~/aed-backups`, newest 7) | `cd ~/aed-monitor && ./backup.sh` |
| Make one every night (once, with the installer) | `./install-pi.sh --daily-backup` |
| Copy it OFF the Pi, to the laptop (PowerShell) | `scp sumit@<pi-address>:~/aed-backups/<file>.tgz .` |
| Copy it to a new Pi (PowerShell) | `scp <file>.tgz sumit@<new-pi-address>:~/aed-monitor/` |
| Restore on the new Pi (after `./install-pi.sh`) | `cd ~/aed-monitor && ./restore.sh <file>.tgz` |
| Restore the Wi-Fi networks too, then reboot | `./restore.sh <file>.tgz --wifi` |

A backup on the same SD card or drive does **not** protect you when that card dies: always copy it to the laptop as well. I2S microphone on a new Pi: `./install-pi.sh --i2s-mic`, then reboot. If your SSH window drops during an install, log in again and run `./install-pi.sh` again (add `--no-apt` once the packages are in): it is safe to repeat.

**Manual way (what we did before the scripts existed):**

**Backup on the old Pi** (copy only; the file holds keys and Wi-Fi passwords, keep it private):

```bash
cd ~ && sudo tar czf aed-backup.tgz aed-monitor/aedmon_config.json aed-monitor/data /etc/NetworkManager/system-connections /var/lib/alsa/asound.state 2>&1 | tail -3; sudo chown $USER:$USER aed-backup.tgz; ls -lh aed-backup.tgz
```

Copy it to the laptop (PowerShell): `scp sumit@aedpi:aed-backup.tgz .`

**On the new Pi**, after `git clone` (see README, "New Pi from scratch") and before `./install-pi.sh`:

| What | Command |
|---|---|
| Copy the backup over (PowerShell) | `scp aed-backup.tgz sumit@<new-name>:` |
| Restore settings and history | `cd ~ && tar xzf aed-backup.tgz aed-monitor/aedmon_config.json aed-monitor/data` |
| Restore Wi-Fi profiles (optional) | `sudo tar xzf aed-backup.tgz -C / etc/NetworkManager/system-connections && sudo systemctl restart NetworkManager` |
| Install | `cd ~/aed-monitor && ./install-pi.sh` |

Never copy the Tailscale identity: sign in the new Pi as a new device (`sudo tailscale up --hostname=<new-name>`) and remove the old device in the Tailscale admin page.

## 11. When the Pi is unreachable (SD card in the PC)

Put the card in the laptop. Only the drive **bootfs** opens in Windows. If Windows offers to "Format", always press **Cancel**. Eject the card before putting it back in the Pi.

| What | How |
|---|---|
| Start without the monitor (Wi-Fi gets the whole Pi) | in `cmdline` add at the end: ` systemd.mask=aed-monitor.service` |
| Start without setup mode | add ` systemd.mask=aed-setup.service` |
| Undo | remove those words again (or on the Pi: `sudo sed -i 's/ systemd.mask=aed-monitor.service//; s/ systemd.mask=aed-setup.service//' /boot/firmware/cmdline.txt`) |
| Run the one-time job in `user-data` again | change the number in `meta-data` (`instance-id: ...`) and the same number in `cmdline` (`i=...`) |

`cmdline` is one single line. Never press Enter inside it.

## 12. What the monitor stores

- No video, ever.
- Snapshot photos: at most 300 (about 10 MB).
- History in a small database: 90 days (about 15 MB).
- Logs: a few MB.

## 13. Status words on the dashboard

| Status | Meaning |
|---|---|
| Ready | green flash about every 5 s: the AED is fine |
| Needs attention | repeated red flashes: battery, pads or self-test |
| Service | red light on continuously |
| No status flash (Dark) | no flash: 9 V battery flat, battery pack out, camera moved or covered |
| In use | green light on continuously (AED switched on) |
| AED beeping | several chirps in 2 minutes (Settings > Sound > Beeps in 2 min; ours 3) |
| Camera error / Camera stuck | no pictures: check the camera cable, then `sudo reboot` |
