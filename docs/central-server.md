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

Open `https://central.example.com`, log in, **change the password** (user menu > Change password), add users.
The server refuses logins and device calls that did not arrive over HTTPS (`X-Forwarded-Proto: https` from the proxy), unless `allow_insecure` is set (`--insecure-dev`, local tests only). Keep port 8090 closed to the network.

* **Backup:** automatic, see "Running it unattended" below.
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

**Without typing on the Pi (new Pis):** with the provisioning kit, put the code on the drive and the Pi links itself on its first start:
`.\aed-kit.ps1 copy -Token aede_XXXXXXXX -Site "Lobby"` (Windows, in `provision/`; the central address is asked once by `.\aed-kit.ps1 init`). `aed-firstboot.sh` runs `aedmon.py --enroll` after Tailscale is up, tries 5 times, and removes the code from the drive afterwards. The enrolment dialog on the platform shows both commands ready to copy.

## Running it unattended

**Pi (nothing to do):** `install-pi.sh` installs the monitor as a service that starts at power-on and restarts on a crash. Its systemd watchdog (90 s) restarts it if the picture analysis stops; a Wi-Fi watchdog timer repairs the network; `--hardware-watchdog` lets the Pi's own chip reboot a frozen Pi (test on the bench first); `--daily-backup` keeps a nightly copy of its settings and data.

**Server on Windows:** right-click `deploy\windows\install-autostart.cmd` > *Run as administrator*, once. It makes the task "AED Central" that starts `run-central.cmd` when the PC starts (no login needed, SYSTEM account). `run-central.cmd` starts the server and starts it again 10 s after it stops for any reason. Log: `central_data\server.log` (rotated at 10 MB). Remove with `install-autostart.cmd remove`. Close a server started by hand first (the port can be used only once). If you publish the server with `tailscale serve`, use `tailscale serve --bg ...` so it survives a reboot. Set Windows to never sleep on this PC.

**Server on Linux:** `deploy/aed-central.service` (`Type=notify`, `WatchdogSec=90`, `Restart=always`).

**Self-watchdog:** every 15 s the server calls its own `/healthz` (on the address it listens on, never through a proxy) and checks that the scheduler ticked in the last 3 minutes. Healthy: it feeds the systemd watchdog. Four failed checks in a row (about a minute): it exits with code 70, and systemd or `run-central.cmd` starts a fresh copy. A crash already ends the process; this catches a hang. `"self_watchdog": false` in the config switches it off (then also remove `WatchdogSec` from the service file).

**Database backups:** once a day (`"backup_hours": 24`, 0 = off) the scheduler writes a consistent copy with SQLite's online backup API to `<data_dir>/backups/central-YYYYMMDD-HHMMSS.db`, checks it (`PRAGMA integrity_check`) and keeps the newest 14 (`"backup_keep"`). Administration > Platform shows the last backup and has **Back up now** (at most once per 5 minutes). Pictures, clips and site images are files in the data folder, not in the database: copy the whole data folder to another disk or cloud folder regularly.
*Restore:* stop the server, copy the chosen backup over `central.db` (delete `central.db-wal` and `central.db-shm` if present), start the server.

**Pi software from the platform:** cabinet page > Actions > **Update software** (administrators; or Configuration > Commands for many cabinets). The Pi runs its own updater (`git` fetch of `main`, compile check, switch), restarts, and goes back to the previous version by itself if the new one does not come up twice. *Go back to the previous software* undoes the last update. The answer of each Pi (new version, "already the newest", or why it could not update, for example files edited on the Pi) appears on the cabinet's Device tab under *Recent commands*. Commands are remembered on the Pi, so a restart never makes it run the same command twice. Pis older than 4.13.0 answer "unknown command": update those once by hand (`git pull`, restart).

## Host it in the cloud (4.14.0)

The server can run on a rented cloud server instead of a PC, so it is reachable from anywhere with a normal
`https://` address, needs no PC left on and no Tailscale on the phones and laptops that open it.

**What you need (you buy these, the software cannot):**
1. A small Linux server: Ubuntu 24.04 (or 22.04, Debian 12), 1 CPU, 1–2 GB RAM, 25 GB disk is plenty for
   dozens of cabinets. For example DigitalOcean, Hetzner, AWS Lightsail, Linode or an Indian provider.
   Turn on the provider's automatic snapshots too.
2. A domain or sub-domain, for example `aed.yourcompany.in`. In the domain's DNS add an **A record**
   pointing to the server's IP address.

**Install (on the new server, about 5 minutes):**
```
ssh root@SERVER-IP
curl -fsSLO https://raw.githubusercontent.com/thinkhealthcareandsafety/aed-monitor/main/deploy/install-server.sh
sudo bash install-server.sh --domain aed.yourcompany.in --admin you@yourcompany.in --org "Your organisation"
```
It installs Python, git and Caddy (free automatic HTTPS certificate), puts the program in `/opt/aed-central`,
the settings in `/etc/aed-central/central_config.json` and the data in `/var/lib/aed-central`, starts the
`aed-central` service (at boot, restarted on a crash, systemd watchdog), opens only SSH, 80 and 443 in the
firewall and keeps daily database backups. It prints the first login. `--dry-run` shows the steps without
changing anything; running it again keeps the existing settings and database.

**Move your existing data from the PC instead of starting empty:**
1. On the PC site: Administration > Platform > **Back up now**.
2. On the PC double-click `deploy\windows\export-data.cmd`. It makes `aed-data.tgz` (database, pictures,
   clips, site photos) in the aed-monitor folder. Copy it to the server:
   `scp aed-data.tgz root@SERVER-IP:/root/`
3. On the server: `sudo bash install-server.sh --domain aed.yourcompany.in --restore /root/aed-data.tgz`.
   Log in with your usual account; cabinets, history and users are all there. The picture paths are
   corrected automatically on the first start.

**Switch the Pis over without touching them:** on the **old** (PC) site open Configuration > Commands,
choose all cabinets and click **Move to a new server…**, then enter `https://aed.yourcompany.in`. Each Pi first
checks that the new server knows it (so it is never left without a server), reports the result to the old
one, saves the new address and continues on the new server. Keep the PC running until every cabinet shows
the command as done and reports on the new site, then turn the PC off (and remove its auto-start with
`deploy\windows\install-autostart.cmd remove` as administrator). Reports that reach the PC after
the backup in step 1 stay on the PC; do the move soon after the backup.

**Afterwards:** update with `sudo bash /opt/aed-central/deploy/update-server.sh` (goes back by itself if the
new version does not start), log with `journalctl -u aed-central -f`, e-mail alerts by filling `smtp` in
`/etc/aed-central/central_config.json` and `sudo systemctl restart aed-central`.

## Host it on Render (4.14.0)

Render's paid plan fits: a **web service** keeps the server running all the time (offline checks, alerts,
backups) and a **persistent disk** keeps the database and pictures over restarts and deploys. Render gives the
HTTPS certificate and can use your own domain. The repository has a ready blueprint, `render.yaml`
(Singapore region, Starter instance, 5 GB disk at `/var/data`, health check `/healthz`).

**Not a fit, for comparison:** Vercel (no always-running process, no disk, 4.5 MB upload limit) and MongoDB
Atlas (the server's database is SQLite; moving to MongoDB would mean rewriting it).

**Set up (about 10 minutes, nothing to install):**
1. Render dashboard > **New > Blueprint** > connect the GitHub repository `aed-monitor` > it reads `render.yaml`.
2. Fill the variables it asks for:
   - `AEDC_ORG`: your organisation's name; `AEDC_ADMIN_EMAIL` and `AEDC_ADMIN_PASSWORD` (12+ characters):
     the first administrator. Used only on the very first start, while the disk is empty.
   - `AEDC_SMTP_HOST`, `AEDC_SMTP_USER`, `AEDC_SMTP_PASSWORD`, `AEDC_SMTP_FROM`: for e-mail alerts
     (optional, port 587 with STARTTLS; set `AEDC_SMTP_PORT` for another port). Leave empty to skip.
3. **Apply.** After the first deploy open the `https://aed-central-xxxx.onrender.com` address it shows and log in.
4. Your own address (optional): service > Settings > **Custom Domains** > add `aed.yourcompany.in`, then add
   the CNAME record Render shows at your domain's DNS. Render issues the certificate by itself.

**Bring the data from the PC (optional, instead of starting empty):**
1. On the PC site: Administration > Platform > **Back up now**, then double-click
   `deploy\windows\export-data.cmd`. It makes `aed-data.tgz`.
2. Add your SSH key in Render (Account settings > SSH Public Keys), then from the aed-monitor folder on the PC
   copy the file onto the disk under the name `restore.tgz` (the exact command, with your service's SSH address,
   is on the service's **Connect > SSH** tab):
   `scp aed-data.tgz SERVICE-ID@ssh.singapore.render.com:/var/data/restore.tgz`
3. Service > **Manual Deploy > Restart service.** On start the server checks the file, puts its data in place
   (the data that was there is kept in `/var/data/before-restore-<time>`), corrects the picture paths and
   renames the file `restored-<time>.tgz`. A damaged file is renamed `restore-failed-<time>.tgz` and nothing
   changes; the log says why. Log in with your usual account.

**Switch the Pis over:** on the old (PC) site, Configuration > Commands > all cabinets > **Move to a new
server…** > your Render address (as for any new server, see *Host it in the cloud* above). Keep the PC running
until every cabinet reports on Render.

**Good to know:**
- `autoDeploy` is off: deploy new versions on purpose with **Manual Deploy > Deploy latest commit**. A deploy or
  restart stops the server for a short time (a disk can be used by one instance only); the Pis keep their
  reports and send them afterwards.
- Render also snapshots the disk daily; the server's own backups are in `/var/data/backups`.
- Logs: the service's **Logs** tab. A Render **Shell** (`/var/data`) is there for inspection.
- Free instances cannot have a disk: keep a paid instance type.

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
