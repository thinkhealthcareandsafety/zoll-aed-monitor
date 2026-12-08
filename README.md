# ZOLL AED Plus Monitor

Watches a **ZOLL AED Plus** in its cabinet with a Raspberry Pi: the camera reads the status window (green tick = ready,
red X = not ready), the microphone listens for its beeps, and the door switch, call button and temperature sensor work
as in the Defibtech cabinets. Built from the Defibtech AED Monitor (`thinkhealthcareandsafety/aed-monitor`); the same
program still watches a Defibtech when Settings > Cabinet > AED type is `defibtech_lifeline`, but here the default is
`zoll_aed_plus`. Both kinds of cabinet report to the same AED Central.

**ZOLL guides:** how the ZOLL signals its status [`docs/zoll-aed-plus.md`](docs/zoll-aed-plus.md) ·
teach the camera the window [`docs/zoll-camera-training.md`](docs/zoll-camera-training.md) (`zolltrain.py`) ·
record everything for a test [`docs/zoll-capture.md`](docs/zoll-capture.md) (`zollcap.py`).
On a new ZOLL Pi: install as below (the clone goes into `~/aed-monitor` so every path in the docs fits), then teach the
camera before you rely on the alerts.

## The Defibtech monitor this is based on

Watches the status light (ASI) of a Defibtech Lifeline AED with a Raspberry Pi
camera, records it and sends alerts. The monitor is `aedmon.py`, the web page is `dashboard.html`. Styles and scripts for the page are in `ui/`. **New teammate? Start with [`docs/GETTING_STARTED.md`](docs/GETTING_STARTED.md).** More documentation (decisions, roadmap, hardware, security, central-system design) is in [`docs/`](docs/README.md); **many cabinets in one place: the central platform is described in [`docs/central-server.md`](docs/central-server.md)**; changes per version are in [`CHANGELOG.md`](CHANGELOG.md).

| AED light | Status shown |
|---|---|
| Short green flash every ~5 s | Ready |
| Short red flash (+ beeps) | AED needs attention (battery, pads, self-test) |
| Red on continuously | Service required |
| No flash | No status flash (battery pack out, 9 V flat, AED missing) |
| Light on continuously | AED switched on |

Needs: Raspberry Pi OS, `python3-pil`, `rpicam-apps`, `git` (and `alsa-utils` for the microphone;
`python3-numpy` is optional: exact beep pitch and 50 ms timing).

## New Pi from scratch (3B+, 4, Zero W ...): the quick way

Everything except your secrets is in this repository: the program, the tools, our Pi-only system files (`pi-files/`)
and the installer `install-pi.sh`.

1. **SD card:** write *Raspberry Pi OS Lite* with Raspberry Pi Imager. In its settings give the Pi its own host name,
   your user name, your Wi-Fi and switch SSH on.
2. **Log in, get the program** (the repository is private: make the read-only deploy key as shown in "First install on a Pi" below):
   ```bash
   sudo apt install -y git
   git clone git@github.com:thinkhealthcareandsafety/zoll-aed-monitor.git ~/aed-monitor && cd ~/aed-monitor
   ```
3. **Moving from another Pi?** Copy your saved `aedmon_config.json` (and `data/` if you want the history) into `~/aed-monitor/`
   first. They hold your keys and passwords and are never stored in GitHub (`aedmon_config.example.json` shows the setting names).
4. **Install:** `./install-pi.sh` (add `--power-guard` on a Pi nobody can reach; `--hardware-watchdog` after bench tests;
   `--dry-run` to see what it would do). It installs the packages, our system files, sets the CPU limit from the number
   of cores, starts the Wi-Fi watchdog timer and installs the monitor service and the Wi-Fi setup mode.
5. **By hand afterwards** (the script prints this list): Tailscale with a new name for this Pi, microphone gain, the site's Wi-Fi.
6. **Check and tune:** `python3 camtest.py` (aim and set the camera, stop the monitor first), `python3 beepcal.py` (beep calibration).

See COMMANDS.md section 14 for the backup and restore commands.

## First install on a Pi

```bash
sudo apt install -y git python3-pil
# read-only access key for this private repository
ssh-keygen -t ed25519 -N "" -f ~/.ssh/aed_deploy -C "$(hostname)"
cat ~/.ssh/aed_deploy.pub        # add on GitHub: repo Settings > Deploy keys (read-only)
cat >> ~/.ssh/config <<'EOF'
Host github.com
  HostName ssh.github.com
  Port 443
  User git
  IdentityFile ~/.ssh/aed_deploy
  StrictHostKeyChecking accept-new
EOF
git clone git@github.com:thinkhealthcareandsafety/zoll-aed-monitor.git ~/aed-monitor
cd ~/aed-monitor && python3 aedmon.py          # test run (prints the dashboard password)
sudo python3 aedmon.py --install-service       # start automatically on boot
```

Pis that nobody can reach on site should refuse to shut down (a shut-down Pi cannot be switched on again
from far away; `sudo reboot` still works):

```bash
sudo systemctl mask poweroff.target halt.target
# real power-off with someone on site:  sudo systemctl unmask poweroff.target halt.target && sudo poweroff
```

The dashboard is **off by default** (monitoring, alerts and snapshots run without it, and the Pi
stays free for the camera). Switch it on when you want to look:

```bash
python3 ~/aed-monitor/aedmon.py --dashboard           # on for 30 minutes, prints the address and password
python3 ~/aed-monitor/aedmon.py --dashboard 60        # on for 60 minutes
python3 ~/aed-monitor/aedmon.py --dashboard always    # on until switched off (also after a restart)
python3 ~/aed-monitor/aedmon.py --dashboard off       # off now
```

Then open `http://<pi-address>:8080` (or `http://aedpi:8080` over Tailscale). Inside the dashboard the
live camera picture is also off until you press **Show live camera**. To get the old behaviour
(dashboard always on), turn off **Settings > Dashboard & storage > Dashboard only when I ask**
and restart the monitor.

## The dashboard

| Page | What it shows |
|---|---|
| Overview | **readiness first**: the status (with how long ago it was verified), four checks (AED status light, beeps, pads and battery with days left, cabinet), a setup checklist, notices, the cabinet card (location, AED, service), a one-line device health (details fold open), compact tools, live camera on request, last 24 hours, beeps and recent events, status guide |
| Trends | 6 h / 24 h / 7 d / 30 d: status timeline, ready share, flash period and counts, CPU, load, temperature, memory, Wi-Fi signal, camera speed, day-by-day table, outage and coverage summary |
| System | health checks in plain words (power, heat, CPU, memory, storage, Wi-Fi, camera, services, clock), meters, network, services, software versions |
| Events | filter by level, search, load more, CSV download, alert delivery log |
| Snapshots | photo on every status change, filter, full-size viewer |
| Settings | Cabinet (name, location, AED model and serial, install and service dates, **pad and battery expiry dates**), Camera, Detection, Sound, Alert rules, Alert channels, Dashboard & storage, Software (updates), Display (theme, refresh rate, time format); unsaved-change markers, allowed ranges, restore defaults |

Buttons: Auto-find light, Adjust box, Zoom, Show live camera, Save photo, Send test alert, Download report
(one text file with health, settings without secrets, events and log for support), Restart monitor, Dashboard off.
System numbers are stored once a minute for 90 days (the `sysmin` table).

## Pads and battery expiry

Enter the expiry dates printed on the pad package and the battery (Settings > Cabinet). The Overview shows the days left.
While 90 days or fewer are left a notice stays on the page, and **one alert** is sent each time a step is passed
(90, 60, 30, 14, 7 days and on the day). The last step is remembered in `data/expiry_state.json`, so a restart does not repeat it.
The AED itself may not report expired pads on its status light (we found nothing in the manuals), so this calendar is the check.

## Beep log (microphone)

The USB microphone listens all the time and every beep or chirp is stored: time, length, pitch,
loudness and the gap since the previous beep (90 days). See the **Beeps heard** card on the
Overview page, or download `http://aedpi:8080/api/beeps.csv`.

Measured on our Defibtech DDU-100 (needs-attention state, `beepcal.py` on the real AED): a chirp of 0.1 to 0.15 s
rising from about 2120 to 2760 Hz, every 10.0 s, in bursts (one burst of at least 40 s, then a long silence). The chirp is
weak: only 2.5 to 4 times louder than the microphone noise, so the microphone must sit a few centimetres from the beeper.

Set-up (once):

```bash
sudo apt install -y python3-numpy
amixer -c 1 sset 'Mic' 25%          # gain; 100% clips, our adapter is noisy
```

Settings > Sound: **Listen for beeps** on, **ALSA device** `plughw:1,0` (see `arecord -l`; `default`
does not work on our Pi), lowest/highest tone `1800` / `3150` Hz, **Chirp strength above noise** `6`
(lower = more sensitive but more false beeps; with numpy only). A chirp must also rise by `300` Hz (`sweep`),
be `1.5` times louder than the learned microphone noise (`loud_x`) and last at most `0.4` s (`max_len`).
The detector also uses the **beat of the series**: after two beeps 10 s apart it expects the next one at +10 s and looks again,
more closely, at those moments (and back for the beeps before the first two). Such beeps are stored with the kind `rhythm` or
`backfill`. A beep must also have at least 3 short frames with a steadily rising pitch, so a click cannot count as a beep.
These are the calibrated defaults. Re-measure with `python3 beepcal.py` (COMMANDS.md, section 10e) after
changing the microphone, its position or the gain. Put the microphone a few centimetres from the AED beeper:
a loud chirp matters more than any setting. A noisy USB sound adapter (rms in the thousands in a quiet room)
hides the chirp; try a powered hub or another adapter.

## Updating (only when you ask)

* Dashboard: **Settings > Software > Check for updates > Update now**
* or on the Pi: `python3 aedmon.py --update`, then restart it

The new version is checked for errors before it is used. If it fails to start it
goes back automatically. **Undo last update** (or `python3 aedmon.py --rollback`)
returns to the previous version.

Settings, passwords, the database and photos stay on the Pi (`aedmon_config.json`,
`data/`) and are never uploaded.

## Wi-Fi setup mode (for installing at a site)

```bash
sudo python3 ~/aed-monitor/aed_setup.py --install    # once; prints the setup password
```

If the Pi has no Wi-Fi for 3 minutes it opens its own network **AED-Setup-&lt;hostname&gt;**
(password printed above, `sudo python3 aed_setup.py --show-password`). Join it with a phone:
the setup page opens by itself (or go to `http://10.42.0.1`). Pick the site's Wi-Fi, type its
password, press **Connect**. A wrong password brings the setup network back after about
2 minutes. While in setup mode the Pi tries its known Wi-Fi again every 5 minutes, so a phone
hotspot that comes back is rejoined by itself. Only 2.4 GHz networks without a login page work.

## Useful commands

| What | Command |
|---|---|
| Show dashboard password | `python3 aedmon.py --show-password` |
| Try without a camera | `python3 aedmon.py --demo` |
| Service status / log | `systemctl status aed-monitor` / `journalctl -u aed-monitor -f` |
| Stop / start | `sudo systemctl stop aed-monitor` / `sudo systemctl start aed-monitor` |
