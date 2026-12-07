# Changelog

Newest first. Version numbers match `VERSION` in `aedmon.py` (shown at the bottom of the dashboard menu).

## 4.11.0 (2026-12-07)
- **Central dashboard** (`/`): fleet counts, open alerts by severity, trends across all cabinets (ready share, temperature with range, humidity, beeps, cabinets reporting; one measure per chart), per-site roll-up, sensor health (status light, microphone, door, climate, call button, Pi), pads and batteries due in 60 days, recent events. New `GET /api/dashboard`. The cabinet cards moved to `/fleet` ("Cabinets").
- **Site pages** (`/site?id=`): address, time zone, notes, contacts (admin can edit), site photo and floor plan (admin upload, JPEG or PNG, 5 MB), its cabinets, trends, open alerts, events and a **picture gallery** with a viewer (keyboard and screen-reader friendly).
- **Pictures:** the Pi uploads the single JPEG taken at each AED status change (`POST /api/v1/device/snapshots`), through the same disk buffer as reports. Stored under `central_data/snapshots/<org>/<cabinet>/`, shown only to logged-in users of the same organisation, kept 90 days and at most 500 per cabinet (Administration).
- **Live sensors** (`/live`): one card per sensor per cabinet with value, level colour plus icon plus word, "updated N s ago" and a sparkline. On demand: the page holds a 2-minute lease; the Pi learns it from the answer to its next contact and pushes a small snapshot every 5 s (`POST /api/v1/device/live`) until the lease ends. A new idle poll (`live_poll_seconds`, default 60, 0 = off) lets the lease be noticed within about a minute. Cabinets nobody is watching show their last report.
- **Privacy:** evidence clips are now **off by default** (`capture.schedule.enabled` false); the code is kept. Single pictures replace them for the gallery.
- **Phase 2 (working, small):** maintenance log with tasks and due list, false-alarm flag and weekly rate, central call list that refuses emergency and short numbers (stored on the platform only, not yet pushed to the boxes), readings CSV per cabinet or site, platform health panel (Administration).
- Fix: `h()` flattens nested lists; band charts no longer fail on a missing `Ynz`.
- Database: additive migration to schema version 2 (new tables `snapshots`, `site_images`, `live_*`, `maintenance_log`, `call_contacts`; new columns on `sites`, `events`, `cabinet_state`, `alerts`).
- Tests: 37 more in `tests/test_central_dashboard.py` and `tests/test_central_phase2.py` (103 central tests in all). Not run on a real Pi or in a real browser.

## 4.10.0 (2026-12-07)
- **Central fleet platform (first version).** New server `aedcentral.py` + `central/` (standard library, SQLite, plain JavaScript pages): Fleet overview, Cabinet detail with history charts, Configuration (sites, cabinets, groups, device settings at organisation/site/cabinet level, commands to one device or a group, one-time enrolment codes), Alerts (missed report, AED status, readings out of range, pad/battery expiry; acknowledge and resolve; webhook and e-mail notifications with retries and reminders), Administration (users and roles viewer/operator/admin, alert thresholds, retention, audit log). Deploy and provisioning steps: `docs/central-server.md`.
- **Pi agent** `centralagent.py` (starts inside `aedmon.py` when `central.enabled`): one report every 30 minutes (configurable from the platform), urgent push on a status or door change, a disk buffer for offline periods (oldest first, safe to repeat), applies the platform's settings, runs the allowed commands. `python3 aedmon.py --enroll URL --token CODE` registers a Pi with its own key.
- **Evidence clips** `capture_policy.py`: 2 minutes in every 30 and on triggers (beeps, loud noise, door opened, AED status problem), with cooldown and a daily cap. The status-light detector and the microphone listener are unchanged and keep running all the time.
- Tests: 66 in `tests/test_central_*.py` (ingestion, alerts and the reporting interval, agent, API, roles, retention). Not yet run on a real Pi or in a real browser.

## 4.9.3 (2026-12-04)
- **DHT22 reader, more robust:** on the real Pi about 1 reading in 5 still lost an edge (the 27 us pulses are sometimes merged by the Pi's interrupt). The same signal is now decoded three ways (high-pulse widths, falling-edge periods, rising-edge periods) and the first one with a correct checksum is used, so a single lost edge no longer fails the reading. Three more tests.

## 4.9.2 (2026-12-04)
- **DHT22 reader fix:** on the real Pi 3B+ about half of the readings failed with "only 37 to 39 bits": the first version released the pin and only then asked the kernel to listen for edges, which takes a few hundred microseconds, so the first bits were lost. Now the edge listener is armed first and `pinctrl` sends the start signal afterwards (low for a few ms, then released). Two more tests. To be re-checked on the Pi with `python3 climatetest.py dht22`.

## 4.9.1 (2026-12-04)
- `climatetest.py`: bench test that reads the sensor directly and prints temperature, humidity and dew point (`python3 climatetest.py dht22`, `sht4x`, `sht3x`). Stop the monitor first.
- **DHT22 / AM2302 support** for the cabinet climate sensor (Settings, Climate sensor: sensor type `dht22`, data pin `climate.gpio`, default GPIO22 = physical pin 15; wiring in `docs/img/dht22-wiring.png`). Read through the kernel GPIO character device (`/dev/gpiochip0`, uAPI v2) with the standard library only: the kernel time-stamps every edge, so no extra package is needed. Up to 4 tries per reading, checksum and range checks, the last 40 pulses are decoded (so a missed first edge does not matter). Same alerts, card and charts as the SHT sensors. Pins 18 to 21 are refused (microphone).
- Tests: 12 more in `tests/test_climate.py` (decode, negative temperatures, checksum, missed edges, distorted pulses, event parsing through a pipe, kernel structure sizes). Not yet tested on a real DHT22 (needs the Pi). The SHT40 is still the better sensor: the DHT22 can fail now and then on Linux.

## 4.9.0 (2026-11-30)
- **Cabinet temperature and humidity sensor (software):** new `climate.py` (SHT4x and SHT3x over the Pi's I2C bus with the standard library only: CRC check, conversion, dew point, alert logic) and a `climate` thread in the monitor. Readings every 30 s (`climate.interval`), stored per minute (average, lowest, highest) in the new `climate` table and kept for `storage.retention_days`.
- **Alerts:** "Cabinet too hot / too cold" (warn at 45 / 5 C, problem at 50 / 0 C), "Cabinet too damp" (warn 90 %, problem 95 %) and "Condensation risk" (air within 2 C of its dew point). Limits come from the Defibtech DDU-2000 manual and can be changed. A reading must stay out of range for `climate.alert_delay_minutes` (10) before an alert, and must come back by a margin to clear. "Temperature sensor not working" after 5 failed reads (including a wiring fault, answers of 125 C and no answer).
- **Dashboard:** new "Cabinet climate" card on the Overview (temperature, humidity, dew point, 24 h range), the Cabinet check card shows the cabinet air and turns amber or red when it is out of range, two new Trends charts (temperature and humidity with limit lines), a "Climate sensor" section in Settings (sensor type, I2C address, calibration offsets, limits). The old "Temperature" tile is now "Pi temperature". Demo mode simulates a sensor with a day of history.
- `install-pi.sh --climate` switches on I2C (`dtparam=i2c_arm=on`) and installs `i2c-tools`; reboot afterwards.
- Tests: `tests/test_climate.py` (20 tests: checksum, conversion, dew point, alert delay and margin, errors), the dashboard checks in `tests/ui_check.js` include the climate card. Not yet tested on a real sensor.

## 4.6.0 (2026-11-20)
- Merged the `dashboard-industry-ready` branch (dashboard 4.4.0 and 4.5.0 work, `beepwatch.py`) with the door sensor into `main`. One line of work from now on: `main`.
- **Door sensor:** magnetic reed switch on GPIO17 (pin 11) and GND (pin 9). Read with `pinctrl` (no extra package), debounced (2 reads, about 1 s), events "Door opened / Door closed" in the log, warning and alert when the door stays open longer than `door.open_alert_minutes` (default 5). Cabinet card on the Overview shows door closed or open (with the time of the last opening). New Settings section "Door sensor" (`door.enabled`, `door.gpio`, `door.open_alert_minutes`, `door.invert` for a normally-open switch). Tests: `python3 -m unittest tests.test_door -v`.

## 4.8.0 (2026-11-24)
- Docs: `docs/climate-sensor.md`, the design for a cabinet temperature and humidity sensor (SHT31 or SHT40 on I2C, wiring, thresholds from the Defibtech manual, software plan). Design only, nothing built.
- Docs: `docs/aed-profiles.md`, a design for supporting other AED models (first target ZOLL AED Plus: status window with a green check or red X instead of a flashing LED, so a new symbol detector, a model setting and per-model beep calibration). Design only, nothing built.
- Docs: `PROJECT_CONTEXT.md` section 9 rewritten for a hand-over to a new AI session or developer (what works on the Pi, what is untested, what is not built, pending owner decisions).
- Settings help text for the pad and battery dates now gives the Defibtech typical lifetimes (pads about 2.5 years after manufacture, standard battery pack about 4 years in standby; the printed date wins). `docs/roadmap.md`: the maintenance log item now lists the manufacturer's checklist, including the after-use steps (self-test, new pads, download the data log).
- Docs: research notes from the Defibtech DDU-2000 series manual in `docs/defibtech-signals.md` (ASI meanings, no-light fault is silent, self-test schedule, causes behind red, status screen, environment limits 0 to 50 °C, questions for Defibtech).
- **Calls work on the Pi.** A call from the Pi to a Linphone phone was established with sound while the monitor kept running (baresip 4.13.0, UDP signalling, SRTP, shared microphone with extra gain for calls). Recipe and checks in `docs/calls.md`. Still to do: tune the microphone gain, test the button and the contact sequence on real hardware, fit the speaker, a provider for real phone numbers.
- **Calls: sound.** A test tone was heard on the phone, so the call path carries sound; the real INMP441 microphone is too quiet for a call. `setup-calls.sh --shared-mic [--mic-gain N]` adds a louder `aedmic_call` to `~/.asoundrc` on top of the existing shared `mic_shared` (the monitor keeps `mic_plug`, unchanged) and points baresip at it. (Correction: the monitor never blocked the microphone, it already used a shared one.) Not yet run on the Pi with a real call.
- **Calls: root cause found.** The failure was the TLS signalling link, not audio, encryption or the baresip version. With `;transport=udp` on the SIP account the call is established and stays up (verified on the Pi with baresip 4.13.0 and a Linphone phone). `set-sip-account.sh` now asks for the transport (default udp).
- **Call bench finding:** baresip 1.1.0 (the Raspberry Pi OS package) closes every call right after it is answered (`Function not implemented`), whatever the speaker, microphone or encryption; ruled out one by one, see `docs/calls.md`. New `build-baresip.sh` (builds the newest released libre and baresip from source into `/usr/local`) and `setup-calls.sh --regenerate` (fresh settings for the new version; the service uses `/usr/local/bin/baresip` when it exists). Not yet run on the Pi.
- **Call system set-up:** `setup-calls.sh` (installs baresip, patches its settings with what was proven on the bench: control port on 127.0.0.1 only, the Wi-Fi interface, G.711 and G.722, mandatory SRTP, the I2S microphone as source; repeatable; keeps `config.orig`) and the service `aed-baresip` (`pi-files/etc/systemd/system/aed-baresip.service`); `set-sip-account.sh` (asks for the SIP user, server and password with hidden input, writes `~/.baresip/accounts` with mode 600, checks the registration); `install-pi.sh --calls`. Tested here on a copy of baresip's default settings; not yet run on the Pi.
- **Call button built into the monitor.** `aedmon.py` watches the button pin (`call.gpio` 27, `call.hold_seconds` 3, debounced); holding it calls the contacts of the call list one after the other (`callflow.py`): a contact that does not answer in `call.ring_seconds`, declines or drops the call within 3 s is skipped, the first that answers ends the sequence, nobody answering raises a critical alert. Every step is logged (`CALL_BUTTON`, `CALL_START`, `CALL_ANSWERED`, `CALL_CLOSED`, `CALL_REFUSED`, `CALL_NOANSWER`) and an alert goes out when the button is held. Emergency numbers are refused in three places (settings, driver, sequence).
- **Calls page:** button pin and hold time, live "Button PRESSED / released" line (also a way to test the wiring), calling state, last call.
- `docs/calls.md`: how it works, the baresip settings proven on the Pi, and what is still open (sound in calls, sharing the microphone, baresip as a service, a provider for real phone numbers).
- Tests: `tests/test_callflow.py` (hold detector and call sequence), `tests/test_call_integration.py` (the monitor against a fake baresip). Not yet tested on the real button or a real answered call with sound.

## 4.7.0 (2026-11-24)
- Layout fix after the first look on the Pi: the Overview columns were unbalanced (a short left column and a very long right one left big empty areas). Camera status and "What to expect next" moved into the left column under the live camera, the right column lists are shorter (5 recent events, 4 beeps), list rows are tighter, and the six System meters sit 3 across (2 on tablets, 1 on phones). Column heights are now within about 10% of each other at 1440 px.
- **Dashboard rebuilt as an operations console.** Same data and the same scripts, a new layout: compact top bar with a **cabinet switcher** and **fleet counts** (Ready, Attention, Offline), a grouped left menu that collapses to icons (and becomes a bottom bar with a "More" sheet on phones), a slimmer status banner, dense tables with sticky headers, camera tools as a toolbar with a "More" menu, flat panels, tabular figures. Think Health colours, Midnight and Ivory themes, and the accessibility rules are kept.
- **New Cabinets page:** the fleet list (name, status, ready 24 h, last flash, pads, battery, door, alerts, version) with filter and search. One row today; the same table will list many cabinets once the central system is connected.
- **New Calls page:** the call list (up to 10 contacts, in order, ring time, on/off), the safety rules and a call log. The server cleans the list on save and **refuses emergency and short numbers**; the page shows which entries were refused. The button and the calling itself are not connected yet.
- `aedmon.py`: new `call` settings (`enabled`, `ring_seconds` 10 to 120, `list`), checked by `callmgr.py`; `/api/state` has a `call` summary.
- **Tests saved in the repo:** `tests/ui_check.js` (every page, 3 screen sizes, dark and light: script errors, sideways scrolling, accessibility with axe-core, the new console parts and the Calls page) and `tests/test_callmgr.py` config tests. Result of the first run: all checks passed, 0 accessibility violations.

## Unreleased
- `HANDOVER.md`: new section 7.1 for the software team (owner requirements): handle network errors with store-and-forward push, the central database, integration with the existing systems, plus our suggestions (API spec, staging, multi-tenant, privacy, monitoring and runbook, remote support, load test, exports). New owner question 7: which systems the company already uses.
- Docs: camera (15-pin ribbon cable fitted) and beep-detector calibration are marked done, as reported by the owner on 2026-11-24 (`HANDOVER.md`, `PROJECT_CONTEXT.md`, `RESEARCH_REPORT.md`). The calibrated values were not reported, so none are recorded.
- Fix in `calltest.py`: it polled `listcalls` in a tight loop with no pause, which crashed baresip ("dumped core"); it now listens for events (`Baresip.wait`). The crash was blamed on the Opus codec at first; that was wrong. Test config on the Pi also needs `net_interface wlan0`, because baresip chose the Tailscale IPv6 address for call audio and the peer was IPv4 ("incompatible address-family", which became a 488).
- `calltest.py`: bench test for calls (`answer` waits for an incoming call and answers it, `dial TARGET` places one). Test config on the Pi now also loads the `opus` and `g722` codecs, because a call to the Linphone phone app with only `g711` was refused with 488.
- Call button, Pi test with a free Linphone SIP account (account details only on the Pi, in `~/baresip-test/accounts`, never in the repository): the Pi registered (`OK`), `dial` placed a call, the phone rang (events `CALL_LOCAL_SDP`, `CALL_RINGING`), `hangup` ended it (`CALL_CLOSED`, reason "Connection reset by user"). Not yet tested: an answered call (`CALL_ESTABLISHED`), audio, and sharing the INMP441 microphone between the monitor and a call (the monitor holds the microphone while it runs).
- Call button, Pi test (baresip 1.1.0, no SIP account): `dial` is understood and answered "could not find UA" (no account), `hangup` with no call returns false, and `dial("112")` is refused by `callmgr` before anything reaches baresip. Still untested: a real call, call events, audio. Next: a SIP account.
- Call button, step 2: `baresip_ctl.py`, driver for baresip over its local control port (netstring JSON; every number checked by `callmgr` first) and `tests/test_baresip_ctl.py` (fake connection). Verified on the Pi (baresip 1.1.0): the control port answers `listcalls`. Not yet verified: `dial`, `hangup` and the event names. The control port must listen only on `127.0.0.1` (the baresip default is `0.0.0.0`; change `ctrl_tcp_listen`).
- Call button, step 1: `callmgr.py` (call safety and call-list rules) and `tests/test_callmgr.py`. Refuses emergency and short codes (999, 112, 108, 994, 911, 100, 101, 102 and more, also when typed like 1-1-2, 0112 or sip:112@host); a call-list entry needs a SIP address or a number of 6+ digits. The baresip driver and the button are not built yet; baresip is not yet installed or tested on the Pi.
- Temporary: a new unit (no password in its config yet) starts with the default dashboard password chosen by the owner. Existing units keep their password. To be replaced by a `--set-password` command.
- **Dashboard look (Think Health):** new `ui/app.css` in the Think Health theme: Midnight (dark, default) and Ivory (light), logo blue `#0086C4`, Manrope font (`ui/fonts/`, served from the Pi, no internet needed), red only for danger. Think Health logo in the header (`ui/img/`), bigger status hero, phone layout with the section tabs at the bottom. Every class name and element id is unchanged, so the scripts in `ui/js/` work as before. `aedmon.py`: `UI_TYPES` also serves `.woff2` and `.png` from `ui/`. Chart and light-strip colours in `ui/js/` moved to the same palette.
- `docs/GETTING_STARTED.md` (and `.pdf`): step-by-step guide for new teammates (tools, GitHub access, Tailscale sign-in, SSH login to the Pi, the dashboard, daily commands, hardware checks, working on the code, troubleshooting, first-day checklist). Passwords are not stored in the repository.
- **Automatic new Pi (provisioning kit, first version):** `provision/`. Copy one folder onto a drive that has plain Raspberry Pi OS Lite; the Pi then names itself (`aed-` + serial), downloads the program from GitHub, runs `install-pi.sh`, joins Tailscale and removes the secrets from the drive. Windows helper `aed-kit.ps1` (`init` once, `copy` per drive). Tests: `bash tests/test_firstboot.sh` (31 checks). The logic is tested; the full flow and the PowerShell script have not yet run on real hardware (see `provision/README.md`, section 6).
- `beepwatch.py`: live microphone watch (a line every 10 s, every sound event with a BEEP / not-a-beep verdict and the reason, gaps between beeps, rhythm check and a summary on Ctrl+C); one line per second in a daily file (old files deleted after 7 days), reopens the microphone if it drops out, `--quiet` for the background, low CPU priority; measuring only, changes no setting.
- `backup.sh` and `restore.sh`: one file with settings, history database (consistent copy), snapshots, Wi-Fi networks and boot config; restore on a new Pi in one command. Tested end to end.
- `install-pi.sh`: new options `--i2s-mic` (INMP441 boot config and first settings), `--daily-backup` (nightly timer, newest 7 kept); a `--background` mode was tried and removed because sudo cannot use the password in a background job (re-running the installer is safe instead); sound cards addressed by name in the hints.
- Beep detector: absolute minimum loudness (`audio.min_rms`) now also applies with numpy, so a very quiet microphone gives no false beeps.
- Docs: `RESEARCH_REPORT` (md and pdf), `PROJECT_CONTEXT`.

## 4.5.0 (2026-11-19)

- Dashboard Overview: new "What to expect next" card. It estimates the next status flash, the next AED chirp
  (or the next 30-minute chirp burst, and says when one is overdue) and the next daily check message,
  from the rhythm the monitor has measured. `/api/state` has a new `forecast` field.

## 4.4.0 (2026-11-19)
- Overview: Camera status card (speed against target, last 5 minutes, newest picture age, picture size, dropped frames, camera restarts).
- Overview: summary strip (status, running time, last flash, last alert, pads and battery days left, Tailscale address, device name).
- Report: `/api/report?days=N` (printable page, Save as PDF from the browser) and `/api/report.csv?days=N`; buttons on the Trends page.

## 4.3.0 (2026-11-16)
- Dashboard rebuilt as modules: `dashboard.html` (markup), `ui/app.css`, `ui/js/*.js`; strict content security policy.
- Accessibility: WCAG 2.x AA checked with axe (0 violations on all pages, light and dark, desktop and phone); labels, landmarks, skip link, screen-reader announcements, keyboard focus, 44 px touch targets, reduced motion.
- Loading, error ("Try again") and offline states on every page.
- Defibtech signal handling: a double blink counts as one indication; chirp windows tracked ("N of 6 caught"); "no chirp heard" notice when the light says Attention but no chirp window comes for 40 minutes.
- `secure-access.sh on|off|status`: dashboard only through Tailscale HTTPS; `--dashboard` prints the https address.
- Docs folder added (`docs/`).

## 4.2.0 (2026-11-13)
- Readiness-first Overview: status check cards, setup checklist, cabinet details, folded device health.
- Cabinet details and pads / battery expiry dates with reminders (90, 60, 30, 14, 7 days and the day).

## 4.1.x (2026-11-02 to 2026-11-12)
- Beep detector: calibrated on the measured AED chirp (about 2120 to 2760 Hz rise, 0.1 to 0.15 s), overlapping 50 ms slices, rising-pitch check over 3+ frames, follow-the-beat rescan (kinds: strict, rhythm, backfill).
- Tools: `beepcal.py`, `beepreport.py`, `camtest.py`.
- New-Pi set-up: `pi-files/`, `install-pi.sh` (CPU limit by cores, network-first start, Wi-Fi watchdog).
- Beep log, Beeps card, CSV download.

Older history: see `git log`.
