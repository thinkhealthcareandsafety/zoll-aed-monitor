# ZOLL AED Plus: data capture on the Pi

Before we write a detector for the ZOLL AED Plus we record what it really does. `zollcap.py` is a separate program: it only records. It does not judge, alert or report to Central, and it does not change the Defibtech monitor (`aedmon.py`). What the manuals say, and the open questions these captures must answer, are in [zoll-aed-plus.md](zoll-aed-plus.md).

Order: **1. bench** (Pi and ZOLL on a table, someone there), **2. site** (in the real cabinet, mostly unattended).

## What it records

| Sensor | Wiring (same as the Defibtech cabinet, [hardware.md](hardware.md)) | Taken from `aedmon_config.json` | What is stored |
|---|---|---|---|
| Camera (Pi camera on the ribbon cable) | CSI connector | `camera.flip`, `camera.crop`, `detection.roi` (the box around the window) | `camera.csv` (each second: brightness and colour of the picture and of the box), `frames.csv` (every frame, captures up to 2 h), photos every 10 s (long runs: 60 s) and a burst on every event, with a 3× close-up of the box |
| INMP441 I2S microphone | VDD pin 1 (3.3 V), GND pin 34, SCK pin 12, WS pin 35, SD pin 38, L/R to GND | `audio.device` (`mic_plug`, the shared microphone in `~/.asoundrc`, so the monitor can keep listening) | `sounds.csv` (every sound: time, length, pitch at start/end, how tonal, loudness, gap), `audio_level.csv` (room noise per minute), full recording in 10 min WAV pieces (captures up to 3 h), a clip of each sound (3 s before, 2 s after) |
| Door reed switch (normally closed) | pin 11 (GPIO17) and pin 9 (GND) | `door.enabled`, `door.gpio`, `door.invert` | `events.csv` (opened, closed) + photos |
| Call button | pin 13 (GPIO27) and pin 14 (GND) | `call.enabled`, `call.gpio` | `events.csv` (pressed, released after N s) |
| Temperature and humidity: SHT40 (I2C) or DHT22 | SHT40: VIN pin 17, GND pin 20, SDA pin 3, SCL pin 5. DHT22: + pin 17, OUT pin 15 (GPIO22), − pin 20 | `climate.enabled`, `climate.sensor`, `climate.interval`, offsets | `climate.csv` (temperature, humidity, dew point) |
| The Pi itself | | | `system.csv` each minute: CPU temperature, power flags (`vcgencmd get_throttled`), load, memory, free disk, Wi-Fi signal |

A sensor that is switched off in `aedmon_config.json` is skipped. Pins 18 to 21 are never used (microphone and amplifier).

Camera defaults differ from the monitor on purpose: 1280×960 at 10 frames a second and EV 0 (the monitor uses 640×480, 25 fps, EV −1 for a bright LED). The ZOLL window is a small, still symbol, so a sharper picture matters more than speed. On a Pi 3B+ the report shows how many frames a second it really managed.

## Files

Each capture is one folder: `~/aed-monitor/data/zoll/<date-time>_<label>/` with the files above, `events.csv` (notes, window colour changes, door, button, errors), `session.json` (settings, Pi model, software version) and `report.txt` (made at the end). `data/` is never uploaded to GitHub.

Size: a 30 min bench capture is roughly 60 to 120 MB (mostly the WAV). A long run with clips only and a photo a minute is roughly 100 to 200 MB a day. Below 500 MB free it stops saving photos and sound and keeps writing the numbers.

## Put it on the Pi

```bash
cd ~/aed-monitor && git pull         # zollcap.py and this guide arrive with the normal update
python3 zollcap.py --help
```

## The commands

```bash
python3 zollcap.py --label ready --minutes 30 --stop-monitor   # stops the monitor, records, starts the monitor again
python3 zollcap.py --note "pads unplugged"                     # from a second SSH window: mark a moment (+ photo burst)
python3 zollcap.py --stop                                      # from a second SSH window: end it early
python3 zollcap.py --list                                      # captures on this Pi and their size
python3 zollcap.py --report data/zoll/<folder>                 # print a report again
```

While it runs you can also type a note and press Enter, or type `stop`. The status line shows time left, frames a second, the window colour, sounds heard, the door and the temperature.

Run it as your normal user, **not with sudo** (the shared microphone `mic_plug` is defined in your own `~/.asoundrc`; `--stop-monitor` uses sudo only for `systemctl`). The microphone is shared, the camera is not: without `--stop-monitor` it refuses to start while the monitor runs, unless you add `--no-camera` (sound and sensors only, the monitor keeps working). Useful options: `--roi x,y,w,h` (box around the window if the monitor has none), `--verbose-sounds` (print every sound), `--audio full|clips|off`, `--photo-every 30`, `--width 640 --height 480 --fps 10` (lighter for a Pi 3B+).

**Long unattended runs** (they must survive closing the SSH window):

```bash
sudo systemctl stop aed-monitor
nohup python3 zollcap.py --label site-week1 --hours 192 > data/zoll/site-week1.log 2>&1 &
# later: python3 zollcap.py --note "..." / --stop ; tail data/zoll/site-week1.log
sudo systemctl start aed-monitor     # after it has ended
```

**Copy a capture to the PC** (PowerShell on the PC):

```powershell
scp -r sumit@aedpi-1:~/aed-monitor/data/zoll/<folder> .
```

## 1. Bench tests (Pi and ZOLL on a table)

Aim the camera at the status window on the left side of the handle first (`python3 camtest.py`, then draw the box with the dashboard's *Adjust box*, or pass `--roi`). Put the microphone where it will sit in the cabinet. Note the ZOLL's serial number, software version (shown during a manual self-test) and pad type in the first note.

| # | Test | Label | How | What we learn |
|---|---|---|---|---|
| B1 | Ready, room light | `ready-day` | 30 min, do nothing | the green check as the camera sees it; does it flash? (report: "bright moments") |
| B2 | Ready, dark | `ready-dark` | 15 min, lights off, cabinet closed | is the window readable without light? Do we need a cabinet light? |
| B3 | Switch on and off | `power-on` | note "on", press On/Off, wait for UNIT OK, note "off", switch off; watch 3 min | X to check in 4 to 5 s; how loud the voice is to the microphone; what the window does in the 2 min after switching off |
| B4 | Manual self-test | `manual-test` | note, hold On/Off for 5 s, let it finish | what a self-test looks and sounds like (it uses battery: do it once) |
| B5 | Batteries out | `batteries-out` | note "out", take all batteries out, 10 min, note "in", put them back (press Battery Reset only with **new** cells) | does the window show the X with no power (the manual says so)? Any sound? |
| B6 | Pads unplugged | `pads-unplugged` | note, unplug the pads, run a manual self-test, switch off, 15 min; plug back, manual self-test | X after the test; **does it beep** for a pad fault, or only for a low battery? |
| B7 | Low battery (if possible) | `low-battery` | a nearly flat battery set from the dealer, 30 min | the once-a-minute beep: pitch, length, shape, loudness at the microphone |
| B8 | Door and button | `sensors` | 5 min: open/close the door, hold the button | the door and button are logged with photos |

## 2. On site (in the real cabinet)

| # | Test | Label | How | What we learn |
|---|---|---|---|---|
| S1 | Day and night | `site-24h` | `--hours 24` | the window in daylight, evening and night in the real cabinet; room noise; cabinet climate |
| S2 | Through a weekly self-test | `site-week1` | `--hours 192` (8 days) | the automatic self-test as seen and heard; any false colour changes from sunlight or people |
| S3 | Real fault | `site-fault` | with the owner: unplug the pads or take the batteries out (as B5/B6) | the fault in the real light and noise of the site |

## After each capture

Read `report.txt`. Check these in order:
- **Camera:** "Colour periods": one long green period for a ready unit. Red only where you made a fault. "Bright moments": none means the window does not flash.
- **Microphone:** the pitch table and "Beep-like sounds". A once-a-minute beep shows as many gaps of 50 to 70 s. Listen to the clips in `clips/`.
- **Timeline:** your notes next to the window changes. How long after each action did the window change?

Copy the folder to the PC and keep it: these captures are the test data for the ZOLL detector.
