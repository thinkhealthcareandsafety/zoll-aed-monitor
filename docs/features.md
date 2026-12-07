# Features of the AED Monitor (box software 4.9.3, 2026-12-04)

Status key: **Working** = tested on the real Raspberry Pi. **Built** = written and tested in software (automated tests or the demo), not yet proven on the real hardware. **Designed** = a written design only. **Planned** = on the list, nothing written.

## 1. What the box watches
| Feature | Status | Notes |
|---|---|---|
| AED status light by camera | Working | Green flash = Ready, red flash = needs attention, steady red = service, dark = no light. Finds the light by itself (Auto-find), or you draw the box; zoom, flip, exposure settings; a status must hold a few seconds before it changes. |
| Beep (chirp) detection by microphone | Working | I2S microphone (INMP441), always on; learns the AED's chirp pattern; calibration tools (`beepcal.py`, `beepwatch.py`). Calibration run done 2026-11-24. |
| "What to expect next" | Built | Predicts the next flash and the next chirp burst, and warns when one is overdue. |
| Door sensor | Working (bench) | Magnetic reed switch on GPIO17; "door open too long" warning (default 5 min). |
| Pads and battery expiry | Working | Dates entered once; reminders at 90, 60, 30, 14, 7 days and on the day. |
| Pi health | Working | CPU, memory, temperature, under-voltage, disk, Wi-Fi signal, camera speed. |
| Cabinet temperature and humidity | Built | Software for SHT40, SHT31 (I2C) and DHT22: readings, dew point, alerts (too hot, too cold, too damp, condensation risk, sensor fault), charts. The DHT22 reads on the Pi (bench test, 2026-12-04); not yet switched on in the dashboard. SHT40 not yet wired. |
| Emergency call button | Built | Hold 3 s to call the company's own team in order (`callmgr.py`, `callflow.py`). Refuses emergency numbers (999, 112, 108, 994 and more). The button itself is not yet tested on the Pi. |
| Voice calls (baresip) | Working (one way) | A real call from the Pi to a phone, with sound, works (encrypted, SRTP). The caller's voice cannot be heard at the cabinet until the speaker and amplifier are fitted. |

## 2. Alerts
| Feature | Status |
|---|---|
| Telegram, WhatsApp, email, webhook, dead-man's-switch ping | Working |
| Rules: minimum level, reminder every N hours, "back to ready" message, daily "still running" message, flood protection, retries | Working |
| Notices for problems that are not the AED status (door left open, sensor fault, no picture, power problem) | Working |
| Acknowledge, resolve, false-alarm flag (central platform) | Working (4.10.0, 4.11.0) |
| Escalation chain, snooze, quiet hours | Planned (central platform) |

## 2a. Central platform (4.11.0)
| Feature | Status |
|---|---|
| Fleet dashboard, sensor health, trends across sites | Working (tested with simulated cabinets, not in a real browser) |
| Site page with contacts, photo, floor plan, picture gallery | Working (same limits) |
| Pictures uploaded at each status change | Working in tests; not yet tried on a real Pi |
| Live sensor cards (on demand) | Working in tests and with the simulator; not yet tried on a real Pi |
| Maintenance log, false-alarm flag, readings CSV, platform health | Working (small) |
| Central call list (emergency numbers refused) | Stored only; not sent to the boxes yet |
| Escalation, quiet hours, PDF reports, staged updates, 2FA, ZOLL profile | Not built |

## 3. The local dashboard (on each box, over Tailscale HTTPS)
- **Pages:** Overview, Cabinets, Trends, System, Events, Snapshots, Calls, Settings. Dark and light, works on a phone, accessible (WCAG 2.1 AA checked with axe).
- **Overview:** status banner, the four checks (AED light, beeps, pads and battery, cabinet), cabinet climate, live camera on demand (it switches itself off after 2 minutes to save power), camera status, "what to expect next", recent events, beeps heard, device health.
- **Trends:** status over time, ready share, flash period, flashes, CPU, load, Pi temperature, memory, Wi-Fi, camera speed, **cabinet temperature and humidity with limit lines**, day-by-day table.
- **Events and Snapshots:** every change with a photo; filters; beep log as CSV.
- **Reports:** printable report (PDF) and CSV; a diagnostics file for support.
- **Settings:** every setting in one place with help text, saved safely; software update with undo; display choices per browser.

## 4. Data kept on the box
SQLite, 90 days (adjustable): events (with snapshot names), per-minute status, per-minute system readings, per-minute climate, beep log. Newest 300 snapshots. Program log: about 4 MB, a few days. Backups: `backup.sh` and `restore.sh`, optional nightly backup.

## 5. Security
Password (temporary default for new units, to be replaced with a `--set-password` command), lock-out after failed logins, request-forgery check, strict content security policy, secrets never shown or stored in GitHub, Tailscale for remote access and HTTPS, call-list safety rule enforced in three places.

## 6. Running and maintaining the box
One-command installer (`install-pi.sh`, with options: power guard, hardware watchdog, I2S microphone, daily backup, calls, climate sensor), a provisioning kit for a new Pi (`provision/`, to be tested on a real Pi), software watchdog, Wi-Fi watchdog, Wi-Fi setup mode, self-update from GitHub with automatic rollback after 90 s of failure, restart and update from the dashboard, command rulebook (`COMMANDS.md`).

## 7. Quality
80 automated tests (calls, door, climate and DHT22 decoding, call safety, baresip control) plus a browser check of every page at three screen sizes in dark and light mode (`tests/ui_check.js`).

## 8. Not built yet
| Item | State |
|---|---|
| **Central platform** (all cabinets, one database, fleet pages, users and roles, escalation, reports, remote configuration and updates) | The software team's job; brief in `platform-requirements.md` |
| Box-to-platform sender (heartbeat every 5 min, full batch every 30 min, queue, enrollment, commands) | Planned, can be built here |
| **Camera schedule** (2 minutes every 30 minutes and on conditions) | Schedule chosen, not built |
| Speaker and amplifier (hear the caller, sound alerts) | Parts being chosen (MAX98357A with a 4 Ω 3 W speaker) |
| Other AED models (ZOLL AED Plus) | Designed in `aed-profiles.md`, a new session was started for it |
| Fan control by temperature | Planned |
| Maintenance log, false-alarm button, incident record | Planned |
| Hardware watchdog test, 2-week soak test | Not done |
| Cabinet weight sensor (HX711) | Idea only |
| Reading the AED's own self-test log | Open question for Defibtech |
