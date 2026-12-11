# ZOLL AED Plus: teach the camera the tick

The ZOLL shows its status as a still symbol in a small window on the left side of the handle: a **green tick** (ready) or a **red X** (not ready). `zolltrain.py` teaches the camera to read it from real pictures taken in your light. Do this before the long `zollcap.py` captures ([zoll-capture.md](zoll-capture.md)): `zollcap.py` uses the same box.

All commands run on the Pi as your normal user (not sudo). Add `--stop-monitor` before the step name when the AED monitor is running: it holds the camera, and is started again at the end. Example: `python3 zolltrain.py --stop-monitor find`.

## 0. Set up
- Put the ZOLL where it will stand in the cabinet, and the camera where it will be fixed, so the window is in view. The window is on the **side** of the handle, so check the angle.
- `cd ~/aed-monitor && git pull`
- If the picture is upside down, blurred or too dark, fix it first with `python3 camtest.py` (stop the monitor for it).

## 1. Find the window (the ZOLL shows the green tick)
```bash
python3 zolltrain.py --stop-monitor find
```
It looks for the green patch in 8 pictures and saves a box around it, with extra room on every side. Copy the two pictures to the PC and look at them:
```powershell
scp sumit@aedpi:~/aed-monitor/data/zoll/find_* .
```
`find_preview.jpg` is the whole picture with the box in yellow. `find_box.png` is the close-up. The box must hold the **whole window**: the X may appear in a different place from the tick. When you have the X showing (step 2), grow the box with `python3 zolltrain.py --stop-monitor find --colour red --add`. If it cannot find the tick, set the box yourself: `find --roi x,y,w,h` (parts of the picture, 0 to 1, e.g. `0.42,0.37,0.14,0.18`).

## 2. Collect close-ups, with a label
One close-up every 2 s for 10 min is 300 pictures:
```bash
python3 zolltrain.py --stop-monitor collect tick --minutes 10 --light day
python3 zolltrain.py --stop-monitor collect tick --minutes 10 --light night     # again in every light
```
| Label | How to get it |
|---|---|
| `tick` | the ZOLL ready, as it normally stands. Collect in **every light**: daylight, evening, night, cabinet light on and off, sun on the glass, door open and shut |
| `x` | take **all batteries out** (the manual says the X shows with no power: this also checks that). Put them back afterwards, and do **not** press the Battery Reset Button with the same batteries |
| `blank` | the window covered by a hand or paper, or the ZOLL taken away. Teaches "I cannot see it" instead of guessing |

`--light` is only a word kept in the file names. The close-ups are in `data/zoll/train/<label>/`, with a wider picture once a minute. Delete a bad close-up (a hand in the way while labelled `tick`) before step 3.

## 3. Learn and test
```bash
python3 zolltrain.py fit
```
It shows the typical green and red share for each label. Then it tests itself fairly: it learns from 4 of every 5 close-ups and reads the fifth, five times over. Look at:
- **"right N of M"**: should be close to 100 %.
- **The DANGER line**: close-ups that were *not* a tick but were read as tick. This must be **0**. If it is not, look at the files it names, collect more of that label in that light, and run `fit` again.

The rule is saved in `data/zoll/model.json`. An answer whose confidence is below 0.6 is given as `unclear`, not as a guess (`--min-conf` changes this).

## 4. Watch it live
```bash
python3 zolltrain.py --stop-monitor live --minutes 10
```
It prints once a second: what it reads (tick, x, blank or unclear), the confidence and the colour numbers. While it runs, switch the lights, open the door, take the batteries out and put them back. Every change of answer is marked `<- changed`.

## 5. Switch the monitor to the ZOLL
When `fit` shows no DANGER and `live` reads the window right, let the monitor watch the ZOLL:

- Dashboard, **Settings > Cabinet > AED type**: choose `zoll_aed_plus`, save. Or in `aedmon_config.json`: `"aed": {"profile": "zoll_aed_plus"}` and `sudo systemctl restart aed-monitor`.
- The monitor then uses the box and rule from `data/zoll/`, with the same picture settings the rule was learned with (size and exposure from `box.json`, 2 pictures a second). It reads the window about once a second.
- Status shown and alerted:

| The camera reads | for at least | Status | Alert |
|---|---|---|---|
| green tick | 10 s (`zoll.tick_seconds`) | **Ready** | recovery message if it was not ready |
| red X | 60 s (`zoll.x_seconds`); the X shows ~5 s at every power-on, so a short X is ignored | **AED not ready (red X)** | yes, critical |
| beeps (microphone on) | 2 in 2 minutes | **AED beeping** | yes, critical |
| blank or unclear | 120 s (`zoll.unclear_seconds`) | **Status window not readable** | warning |
| no rule taught yet | | **Camera not taught** | warning |

Then the usual confirm time (Settings > Detection > Confirm time, 20 s) applies before the status changes. The hold times are under **Settings > Detection > ZOLL AED Plus**. After teaching again (`collect`, `fit`) the monitor loads the new rule by itself within a minute; no restart needed. Switch back with AED type `defibtech_lifeline`: the Defibtech detection is unchanged.

Not done yet: Central shows the same status codes with its Defibtech titles (for example "Flash colour unclear" for an unreadable window), the dashboard's status guide still describes the Defibtech light, the AED type cannot be set from Central, and the beep detector is still tuned for the Defibtech chirp (the ZOLL low-battery beep must be recorded first).

## Teach it from anywhere (Render trainer page)
The Pi connects **out** to a small page on Render, so you teach it from any browser with no VPN or port forwarding. The picture and your clicks go through Render; the close-ups and the rule stay on the Pi.

1. **Render:** Dashboard > New > Blueprint > this repository, deploy the `zoll-trainer` service (free plan). Set `ZOLL_PI_TOKEN` (a long random secret, 16+ characters) and `ZOLL_PASSWORD` (8+ characters).
2. **Pi:** `cd ~/aed-monitor && git pull`, then
   ```bash
   export ZOLL_URL=https://zoll-trainer.onrender.com ZOLL_PI_TOKEN=<same secret>
   python3 zollremote.py --stop-monitor
   ```
3. **Browser:** open the Render URL (user `zoll`, your password). Drag a box round the status window > *Save box*. Show the tick on the ZOLL > *Record TICK* (press again to stop); take the batteries out for *Record X*; cover the window for *Record BLANK*. Record in every light, then *Learn*. The right side then shows READY / NOT READY live.
4. Ctrl+C on the Pi ends it and starts the monitor again; then continue at step 5 above.

The free Render plan sleeps when idle: the first page load can take a minute.

## Send me
The output of `fit`, a few lines of `live`, and `find_preview.jpg`. If something is read wrong, also the close-ups it named. With those I can build the ZOLL detector into the monitor.

## How it reads the window (for the team)
Each close-up is reduced to five numbers: the share of clearly green pixels, the share of clearly red pixels, their difference, brightness and colour strength. `fit` stores the typical numbers of each label. `live` (and later the monitor) answers with the closest label, or `unclear` when the close-up is far from everything learned or between two labels. It is simple on purpose: easy to check, no extra software, and it runs on a Pi 3B+. If real pictures show that colour alone is not enough (for example a tick that is not green in the dark), the next step is the shape of the symbol, and the close-ups collected now are the material for that.
