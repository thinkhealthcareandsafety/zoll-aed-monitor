# AED Central: the fleet platform

Built in version 4.10.0, extended in 4.11.0 (dashboard, site pages with pictures, live sensors) (server `central/`, started with `aedcentral.py`; Pi side `centralagent.py` and `capture_policy.py`).
It follows `central-system.md`. Decisions taken while building it are at the end of this page.

## What it is

| Part | Where | Notes |
|---|---|---|
| Server | `aedcentral.py`, `central/` | Python standard library and SQLite only (same style as the Pi program, nothing to `pip install`). Pages are plain HTML and JavaScript in `central/web/`. |
| Pi agent | `centralagent.py` | Runs inside `aedmon.py` when `central.enabled` is on. Nothing changes for the detector, the microphone or the local dashboard. |
| Capture rules | `capture_policy.py` | Pure functions: when to record evidence. |

Pages: **Overview** (summary figures; views for cabinet status, site trends and user activity), **Cabinets** (every cabinet in one table, camera button per row), **Cabinet** (tabs: overview, live sensors, history, events, pictures and clips, maintenance, device; *View Live Camera* and an actions menu), **Site** (tabs: overview with contacts, photo and floor plan, cabinets, trends, pictures, events), **Events** (search, filter, sort, detail), **Alerts** (active, open, acknowledged, history), **Configuration** (sites, cabinets, groups, commands, default settings), **Administration** (users, alert rules, notifications, data retention, platform health). The sidebar collapses with the hamburger button and remembers its state. Live sensor readings are shown only inside a cabinet's page.

## How a cabinet reports

* Every `report_minutes` (default **30**) on the wall clock, with a small per-device offset so the fleet does not call at the same second. One report holds: AED status and how much of the period it was Ready, cabinet temperature and humidity (average, lowest, highest), Pi temperature, Wi-Fi, beeps heard, door, pad and battery dates, new events, command results.
* **Urgent push:** when the AED status changes (bad or recovered) or the door opens/closes, a report goes at once (at most one every 2 minutes), so a red light does not wait up to 30 minutes.
* **Offline:** every report is written to `data/central_outbox.db` first. When the network is down they pile up (up to 3000, about 60 days) and are sent oldest first, in batches of 20, with a growing pause between tries. Each report has an id, so a repeat after a lost answer is ignored by the server. A Pi whose clock is not set yet (no NTP) waits instead of sending 1970 dates.
* **Online/offline on the platform:** *online* until `report interval + grace (5 min)`, *late* until two intervals + grace (warning alert "Scheduled report missed"), then *offline* (critical alert "Cabinet offline"). It clears by itself when a report arrives. With the default 30 minutes that is 35 and 65 minutes. Command polling (optional, see below) does not count as a report.

## Camera and microphone

* The **microphone listener and the status-light detector are not changed**: they run all the time, as before.
* The platform has **evidence clips** (code kept, **off by default since 4.11.0** because the owner requirement says no video leaves the box; turn on `capture.schedule.enabled` per site or cabinet only with the owner's approval): a zip of JPEG frames from the live camera picture (no ffmpeg needed). They are recorded
  * every `interval_minutes` for `duration_seconds` (default **every 30 minutes for 2 minutes**, 1 frame per second), and
  * on a **trigger**: beeps (default 1 beep within 120 s), loud noise (off by default, RMS threshold), door opened, AED status becoming a problem. A cooldown (300 s) and a daily cap (120) protect the disk and the uplink.
  A trigger that fires while a clip is running only extends it. Clips wait in the buffer like reports and are uploaded after them.
* All of this, the report interval and a few monitor settings (beep SNR and loudness, door alert time, cabinet temperature warnings) are set on the platform: **Configuration**, at three levels: organisation default, site, cabinet. A blank field inherits. The Pi shows "applied" once it reports back with the new version.

## Deploy the server

On any small Linux machine or VM (Debian/Ubuntu, Python 3.9 or newer) with a DNS name pointing to it.

```bash
sudo apt install -y python3 caddy git
sudo useradd --system --home /var/lib/aed-central --shell /usr/sbin/nologin aedcentral
sudo git clone git@github.com:thinkhealthcareandsafety/aed-monitor.git /opt/aed-central
sudo mkdir -p /etc/aed-central /var/lib/aed-central
sudo cp /opt/aed-central/central_config.example.json /etc/aed-central/central_config.json
sudo chown -R aedcentral:aedcentral /var/lib/aed-central
sudo chmod 640 /etc/aed-central/central_config.json && sudo chgrp aedcentral /etc/aed-central/central_config.json
# first organisation and administrator (prints a generated password once)
sudo -u aedcentral python3 /opt/aed-central/aedcentral.py --config /etc/aed-central/central_config.json --init --org "My Company" --admin you@example.com
sudo cp /opt/aed-central/deploy/aed-central.service /etc/systemd/system/ && sudo systemctl enable --now aed-central
# HTTPS: edit the host name in deploy/Caddyfile.example, then
sudo cp /opt/aed-central/deploy/Caddyfile.example /etc/caddy/Caddyfile && sudo systemctl reload caddy
```

Open `https://central.example.com`, log in, **change the password** (Administration > My password), add users.
The server refuses logins and device calls that did not arrive over HTTPS (`X-Forwarded-Proto: https` from the proxy), unless `allow_insecure` is set (`--insecure-dev`, local tests only). Keep port 8090 closed to the network.

* **Backup:** copy `/var/lib/aed-central/central.db` (use `sqlite3 central.db ".backup out.db"` while running) and the `clips/` folder.
* **E-mail alerts:** fill `smtp` in the config file and restart; add recipients and/or a webhook under Administration. Without either, alerts are still shown on the Alerts page.
* **Update:** `cd /opt/aed-central && sudo git pull && sudo systemctl restart aed-central` (the database upgrades itself).
* **Health check:** `GET /healthz`.

## Provision a Pi

1. Install the Pi as usual (`install-pi.sh`, see README). It must have aedmon 4.10.0 or newer.
2. On the platform: **Configuration > Sites** (create the site), **Cabinets > Add cabinet**, then open the cabinet and press **Create enrolment code** (shown once, valid 24 hours, one use).
3. On the Pi:
   ```bash
   cd ~/aed-monitor
   python3 aedmon.py --enroll https://central.example.com --token aede_XXXXXXXX
   sudo systemctl restart aed-monitor
   ```
   The Pi exchanges the code for **its own key** (stored hashed on the server, in `aedmon_config.json` mode 0600 on the Pi, masked in the Pi dashboard). The first report arrives within a minute; the cabinet turns *Online* on the Fleet page.
4. To replace a Pi: create a new enrolment code for the same cabinet; the old key stops working at once. **Revoke device** does the same without a replacement.

The one-time-code fields `central.url` and `central.enrollment_token` in the first-boot kit (`provision/`) are still not used by `aed-firstboot.sh`; enrolment is the manual command above for now.

## Dashboard, site pages, pictures and live sensors (4.11.0)

* **Dashboard** `GET /api/dashboard?hours=`: counts, alerts by severity, hourly fleet trends, site roll-up, sensor health, expiry list, events. Sensor health counts, per kind, cabinets that are ok / warning / critical / unknown; offline or never-reported cabinets are unknown. The call button is only known while a cabinet is pushing live data.
* **Site** `GET /api/sites/<id>`, `/snapshots`, `/image/photo|floorplan` (PUT and DELETE are admin only). Contacts are edited with `PUT /api/sites/<id> {"contacts": [...]}`.
* **Pictures:** the Pi sends one JPEG per status-change event (name from `events.snapshot`). The server checks the name, the JPEG signature and a 2 MB cap, ignores repeats, links the picture to its event by the Pi's event id (so the order of arrival does not matter), and serves it only to logged-in users of the same organisation with `Content-Security-Policy: default-src 'none'`. Retention: `retention_days.snapshots` (90) and `max_snapshots_per_cabinet` (500). The server does not make thumbnails (no image library); the browser scales the full picture (typically under 150 KB).
* **Live sensors** (on demand, polling):
  1. A cabinet page calls `POST /api/live/lease {"cabinet_id": N}` every 30 s while it is open. A lease lasts 120 s.
  2. Every answer to the Pi (report or poll) carries `live: {active, seconds, interval}` and `poll_seconds`. The Pi polls every `live_poll_seconds` (default 60, minimum 15) when idle, so it learns of a lease within about a minute.
  3. While the lease is active the Pi posts a snapshot every 5 s to `/api/v1/device/live` (fields of its own `GET /api/state`, whitelisted and range-checked by the server). The server stores it only while a lease exists, plus about 15 minutes of numbers for sparklines.
  4. The page polls `GET /api/live` every 3 s. Cards turn "unknown" (and say "Stale") when the push is older than 20 s or the cabinet is offline; the last values stay visible. Server-Sent Events were not used: the standard-library server answers a request at a time per thread, and polling is simpler and proxy-friendly.
  The agent thread does the network work; the detector and the microphone are not touched, and a failing or slow platform only ends the push (6 s timeout).
* **View Live Camera** (off unless `live_picture.enabled` is on for the cabinet; operators and administrators): `POST /api/cabinets/<id>/camera/start` opens a session for that user and cabinet (one per user: a new one replaces the old one) and also takes a live lease. Every device answer carries `camera: {active, interval: 2}`; the Pi then sends a JPEG every 2 s (at most 400 KB) to `/api/v1/device/live-picture`. The first picture starts the 30-second clock; if none arrives within 90 s the session ends as "no answer". `GET /api/cabinets/<id>/camera` gives the state (`connecting`, `live` with `seconds_left`, `ended`, `off`); `POST .../camera/stop` ends it early (the page also stops it when the dialog closes or the page is left). The server refuses pictures when no session is live, stores only the newest file per cabinet (`central_data/live/<org>/<cabinet>.jpg`) and deletes it after 10 minutes. Each start is written to the audit log (`camera.view`). It is a refreshed still, not video, but it lets someone see the cabinet's surroundings: allow it only where that is acceptable.
* **Events** `GET /api/events?cabinet_id=&site_id=&level=critical,warning&q=&since=&sort=time|severity&order=desc|asc&limit=&offset=`: events of the organisation with cabinet, site and picture id, plus counts per level for the same filters.
* **Phase 2 pieces that work:** maintenance log (`/api/cabinets/<id>/maintenance`, `/api/maintenance/open`), false-alarm flag and 7-day rate, central call list `/api/call-contacts` (validated with `callmgr.clean_list`: emergency and short numbers are refused on save), `GET /api/reports/readings.csv`, `GET /api/platform/health`.
* **Scaffolding or not built:** see `roadmap.md` ("Status after 4.11.0"). The central call list is stored but not yet sent to the Pi; there is no UI page for it.

## Security

* Users: scrypt password hashes, 12+ characters, lock for 5 minutes after 8 wrong passwords, HttpOnly SameSite=Strict session cookie (12 h), a CSRF header on every change, strict content security policy (no inline scripts).
* Roles: **viewer** (read), **operator** (+ acknowledge/resolve alerts, snapshot, clip, report now, test alert), **administrator** (+ configuration, users, restart monitor, retention, enrolment). Every query is scoped to the user's organisation; another organisation's cabinet returns 404.
* Devices: a device key only identifies its own cabinet; the payload cannot name another one. Enrolment codes are single use, expire in 24 hours, and are rate limited. Commands are a fixed list (`sync_now`, `take_snapshot`, `record_clip`, `send_test_alert`, `restart_monitor`); there is no remote shell and no remote update.
* **Audit log:** every login, configuration change (before and after), user change, command, alert acknowledge/resolve, enrolment and revoke, with who and from which address. Secrets and password hashes are never written. Kept forever by default (Administration > retention).

## Tests

```bash
python3 -m unittest discover -s tests -p "test_central*.py" -v
```
* `test_central_ingest.py`: reports stored against the key's cabinet, duplicates, buffered backlog and order, bad data, authentication, enrolment, clip upload.
* `test_central_alerts.py`: the 30-minute interval (online / late / offline and recovery), out-of-range readings, AED status, expiry, maintenance mode, acknowledge/resolve, notifications and retries.
* `test_central_agent.py`: the real Pi agent against the real server: one report per slot (49 in a day including start-up), urgent push, offline buffering and restart safety, lost replies, the capture schedule (2 minutes in 30) and each trigger, configuration and commands from the platform.
* `test_central_api.py`: login lock-out, CSRF, roles, organisation isolation, configuration validation and versioning, audit log, group commands, retention.

Not tested here: a real Raspberry Pi with a camera, a real browser (the pages were syntax-checked and served, not rendered), a real mail server, and load.

## Decisions and assumptions

* **Stack:** the repo has no web framework and no pip dependencies, so the server is standard library Python + SQLite (WAL) + plain JavaScript. SQLite is fine for hundreds of cabinets (about 48 rows a day each); moving to PostgreSQL would only touch `central/db.py` and the SQL in `central/`.
* **Camera:** the detector must watch continuously to see the 5-second status flash, so "camera on a schedule and on triggers" is implemented as *evidence recording*, not as switching the detector off.
* **Reporting:** the 30-minute report from the brief, plus urgent pushes, instead of the 30 to 60 second heartbeat in `central-system.md` (offline is detected after about 65 minutes, not 3).
* **Idle poll (assumption):** the live view needs the Pi to ask the platform now and then. Default one tiny request a minute (`live_poll_seconds`); set 0 to switch off, then a live view starts only at the next 30-minute report. This does not count as a report, so "late" and "offline" are unchanged.
* **Viewers see live sensor readings** on a cabinet page (it only asks the cabinet to push for two minutes) but cannot start the camera. Change the role of `POST /api/live/lease` in `central/api.py` to `operator` if that is too open.
* **Organisations:** every table carries `org_id` and the code is organisation-scoped, but there is no screen to create a second organisation yet (`init_org()` in `central/app.py` does it).
* **Resolving an alert by hand** closes it; if the cause is still there a new alert opens at the next check. Use *Acknowledge* to stop being nagged while it is being fixed.
* **Late reports** (after an outage) are stored in the history and their events are kept, but only the newest report decides the current state and alerts, so a problem that began and ended during an outage appears in the history, not as an alert.
* Not built yet: two-factor login, signed software updates, per-organisation creation UI, a daily/weekly report e-mail, call-list and call-log sync, a service worker/offline mode for the web pages.
