# Platform requirements for the software team

Status: **brief for the platform team, 2026-12-04.** The box ("edge") software is mostly built. The platform ("centre") does not exist yet and is the main job. Read this first, then `HANDOVER.md` (what works, what does not, the task list), `central-system.md` (first design), `PROJECT_CONTEXT.md` (how the repo works) and `roadmap.md`.

Words: **edge** = the Raspberry Pi in the cabinet. **Centre / platform** = the server and web app you build. **Cabinet** = one AED with one edge box.

## 1. Goal
One place where staff and customers see every AED cabinet, are told quickly when one needs attention or goes silent, and keep the records needed for audits. Target: 100+ cabinets, several companies and sites.

## 1a. Owner requirements (2026-12-04)
These come from the owner and override anything below that disagrees.
1. **A platform with proper pages** (list in 1b). All the cabinets of one **organisation** are connected to **one central database**.
2. **One central place** shows every cabinet's status at once, and each cabinet can also be opened **separately**.
3. The platform can **configure** every site and cabinet, **update** the boxes, and **perform actions** on them (restart, photo, test alert, test call, update).
4. **Every cabinet sends all its monitoring data to the central database every half hour.**
5. The platform has an **alert system** that sends alerts (channels and escalation in 4.3).
6. **Microphone always on** (continuous chirp detection) on every box.
7. **Camera schedule:** the camera runs **2 minutes continuously every 30 minutes**, and also starts **on conditions**: a beep or chirp burst, the status not Ready, the door opening, the call button, a restart, or a request from the centre or the local live view. It stays on while the condition lasts and for 2 minutes after.

**How this changes the design (proposed, the owner should confirm the three decisions below):**
- **Data every 30 minutes:** one batch per box per half hour with everything since the last batch (status summary, events, beeps, per-minute climate and system rows, door and call log, snapshots, expiry, version). Alerts and critical events are **not** held back: they are sent at once.
- **Decision A, offline detection:** with only a half-hourly upload a dead box would be noticed after 30 to 60 minutes. Recommended: add a tiny **heartbeat every 5 minutes** (under 1 KB: status, version, uptime) and mark a box **Offline after 12 minutes**; the full batch stays every 30 minutes. If the owner wants no 5-minute traffic at all, Offline becomes "no data for 35 minutes".
- **Decision B, silent faults:** a dark or dead AED is silent (Defibtech DDU-2000 manual), and the camera is the only way to see it. With a 2-minute window every 30 minutes such a fault can go unseen for up to 28 minutes. Accepted by the owner's schedule; the platform shows **"verified X minutes ago"** per cabinet and raises "camera window missed" if no window completed in 40 minutes.
- **Decision C, camera stays on while not Ready:** if the last window saw anything but a green flash, the camera stays on until the AED is Ready again (so a fault is followed live, not once per half hour).
- Camera load: 2 minutes in 30 is about 7 % of the time (about 93 % less than always on).
- Photos: **snapshots only**, taken on status changes. No video leaves the box (privacy; see 4.10).
- Spread the load: each box starts its window at a different minute (offset from its id) so the fleet does not all wake at once.

## 1b. Pages of the platform
1. **Sign in**, organisation switcher.
2. **Fleet overview:** counts (Ready, Attention, Offline), list, grid and map, filters by organisation, site, status; "verified X minutes ago".
3. **Cabinet** (one page per cabinet, tabs): Overview and live status, Status history, Beeps, Photos, Climate, Door, Calls, Expiry and maintenance, Settings, Device health, Activity (audit).
4. **Sites:** create, edit, assign cabinets, address, contacts, floor plan.
5. **Alerts:** active and history, acknowledge, snooze, false alarm.
6. **Alert rules and contacts:** channels, escalation chain, on-call schedule, quiet hours and maintenance windows.
7. **Maintenance:** pad and battery expiry calendar, service visits, tasks, spare stock.
8. **Updates:** versions per box, staged rollout, rollback.
9. **Devices and provisioning:** enrol a box (one-time code, QR), replace a box, rotate or revoke a key.
10. **Actions:** per cabinet and in bulk: restart, photo now, test alert, test call, update, apply settings; every action is logged.
11. **Reports:** readiness, outages, incidents, calls, expiry, climate; PDF, CSV, scheduled email.
12. **Users, roles, organisations, audit log.**
13. **Settings:** integrations, retention, notification providers.
14. **Platform health** (status of the server and queues).

## 1c. Additions recommended (not asked for, worth deciding on)
- **Incident record:** when the AED is switched on or a status goes critical, create an incident with time, photos, who was told and who acknowledged; closed with notes (needed for audits and insurance).
- **Power-cut and tamper alerts:** report loss of mains power (needs a small battery pack or a "last gasp" message), door open too long, unit moved or unplugged.
- **Maintenance windows:** mute alerts during a planned service so nobody is woken for nothing.
- **Mobile app or installable web app with push notifications** for technicians, and a **scan-the-QR** page for a cabinet.
- **Health score and trend** per cabinet (readiness, climate stress, battery trend) to plan visits before something fails.
- **Webhooks and a read API** so customers and the owner's other systems can use the data.
- **Time zones, languages, data retention rules and export** per organisation.
- **Self-test log:** keep the AED's own daily, weekly, monthly and quarterly self-test results when they can be read (question open for Defibtech).

## 2. What the edge does today (do not rebuild it)
- Watches the AED status light with a camera (green flash = ready, red = attention, steady red = service), listens for the chirps with a microphone, reads a door switch, an emergency call button and a temperature and humidity sensor.
- Keeps 90 days of history in SQLite, sends alerts itself (Telegram, WhatsApp, email, webhook), shows a local dashboard (`aedmon.py`, `dashboard.html`, `ui/`).
- Calls the company's own team from the call button (never emergency numbers).
- Updates itself with `git pull`, rolls back after 90 s of failure.

The edge has **no link to a centre yet**. It only has a local HTTP API (below) and an optional dead-man's-switch URL (`alerts.ping_url`).

## 3. Split of work
| | Edge | Platform |
|---|---|---|
| Decides status, beeps, door, climate, calls | yes | no |
| Works with no network | yes, fully | n/a |
| Local screen | simple "device console" for installers | |
| Fleet view, users, escalation, reports | no | yes |
| Permanent record | 90-day buffer | yes (PostgreSQL) |
| Settings | local file today | held centrally, pushed to the edge |

Keep the edge software as it is, with small additions so it can talk to the centre (section 6).

## 4. Platform requirements
Priority: **M** = must have for the first release, **S** = should, **C** = could.

### 4.1 Fleet and cabinets
- M: fleet page with every cabinet (status, last seen, pad and battery days left, climate, door, version), filters by company, site and status, search. Cabinet page: live status, photos on status changes, event log, charts, call history.
- M: **Offline** when no heartbeat for 12 minutes (5-minute heartbeat, see 1a decision A), with an alert. Show "box offline" differently from "message late", and show how many messages a box still has queued.
- S: map and floor plan per site. C: QR code per cabinet that opens its page.

### 4.2 Accounts and access
- M: companies, sites, users, roles (admin, technician, viewer, company viewer); a customer sees only its own cabinets. M: audit log of every change and every acknowledgement.
- S: single sign-in with the company's own system (OIDC / SAML). S: two-step sign-in for admins.

### 4.3 Alerts and escalation
- M: alert rules by level and cabinet; channels app, WhatsApp, SMS, email, voice call, webhook; **escalation chain** (first person, then the next after N minutes); acknowledge, snooze, **false-alarm flag**; flood protection; recovery message.
- M: the platform must also raise its own alert if the edge's own alerts fail (an edge that is online but cannot send).

### 4.4 Maintenance and expiry
- M: pads and battery expiry per cabinet with reminders at 90, 60, 30, 14, 7 days and on the day; service visits and tasks with owner and due date; a monthly check list. The Defibtech DDU-2000 manual's maintenance checks are in `roadmap.md`.
- S: spare pads and battery stock list.

### 4.5 Settings and provisioning
- M: each cabinet's settings stored centrally (alert contacts, expiry dates, thresholds, call list, climate limits) and pushed to the edge; the edge reports which settings version it runs.
- M: **provisioning**: one-time enrollment code from the centre, the edge registers itself and receives its own device key (replace the shared download key and shared Tailscale key now used in `provision/`). S: ready-made Pi image built on GitHub.
- M: replace a box: new box takes the old cabinet's settings in minutes.

### 4.6 Updates
- M: staged rollout (one test cabinet, then 10%, then all) with automatic rollback; a clear list of which version each box runs.

### 4.7 Reports and compliance
- M: per cabinet and per site: readiness share, outages, incidents, call log, expiry list, **temperature and humidity records with the limits**; PDF and CSV. S: scheduled weekly report by email.

### 4.8 Calls
- M: the call list per cabinet is edited centrally; the platform shows the call log (who, when, result). The "never an emergency number" rule is enforced in the edge (`callmgr.py`); the platform must enforce it too when saving a list.
- S: the centre can start a test call and see the result.

### 4.9 Integrations
- S: ticket or service desk, customer records and invoicing, SMS and WhatsApp providers, staff sign-in. Which ones come first is an open question (section 10).

### 4.10 Operations and security
- M: HTTPS only, a secret key per device (rotatable, revocable), customer data separated, backups with a tested restore, monitoring of the platform itself, a status page. M: privacy and legal review for India and Malaysia before real customer data (photos of the area around a cabinet can show people).
- Tailscale stays for admin and support only. The database is never public.

## 5. New facts the platform should show (added after `central-system.md`)
- **Cabinet climate:** temperature, humidity, dew point; alerts "too hot / too cold / too damp / condensation risk"; sensor fault. The edge limits come from the Defibtech manual (operating range 0 to 50 C, up to 95 % humidity).
- **Call history** and call-button state.
- **Door:** open, closed, open too long.
- **AED model** (profile): Defibtech now; the ZOLL AED Plus (green check or red X instead of a flashing light) and others later, see `aed-profiles.md`. One platform must handle several models.
- **Camera duty cycle** (owner schedule in 1a): the camera runs 2 minutes every 30 minutes and on conditions; show "sleeping / watching" and "verified X minutes ago".

## 6. What the edge must add (proposed contract, not built yet)
All calls are HTTPS to the centre with `Authorization: Bearer <device key>`, JSON, UTC times as Unix seconds. The edge starts the connection (no inbound ports). The edge keeps a local queue (SQLite) and resends in order after a network failure; every item has an id so the centre can drop duplicates.

**Enrollment** `POST /v1/enroll` `{ "code": "<one-time code>", "hostname": "aedpi", "version": "4.9.3" }` returns `{ "device_id": "...", "device_key": "...", "heartbeat_seconds": 60 }`.

**Heartbeat** `POST /v1/heartbeat` every 5 minutes (tiny: status, version, uptime, queued), and the **full batch every 30 minutes** (same endpoint with `"full": true`, plus the events, climate rows and snapshots below). Alerts and critical events go out immediately. The fields are the ones the edge already serves at `GET /api/state` (names kept on purpose):
```json
{ "id": "uuid", "ts": 1796000000, "version": "4.9.3", "uptime": 86400,
  "status": "READY", "level": "ok", "title": "Ready", "detail": "...", "since": 1795990000,
  "last_flash": {"colour": "G", "ago": 2.1}, "period": 5.0,
  "audio": {"enabled": true, "beeps": 0},
  "door": {"enabled": true, "state": "closed", "open_for": null},
  "climate": {"enabled": true, "t": 24.5, "h": 52, "dew": 13.9, "error": null},
  "call": {"enabled": true, "state": "idle", "contacts": 3},
  "expiry": {"pads": {"days": 600, "level": "ok"}, "battery": {"days": 900, "level": "ok"}},
  "sys": {"cpu": 12, "temp": 52.1, "wifi_dbm": -58}, "queued": 0,
  "settings_version": 12, "aed_profile": "defibtech-ddu100" }
```
The centre answers `{ "ok": true, "settings_version": 13, "commands": [ ... ] }` so one request also delivers news.

**Events** `POST /v1/events` batch of `{ "id", "ts", "level", "status", "message", "snapshot": "name.jpg" | null }`; the edge already writes these (table `events`). **Snapshots** `PUT /v1/snapshots/<name>` after the event that references it. **Call log** is sent as events (`CALL_*` statuses). **Per-minute climate** can be sent as `POST /v1/climate` rows `[ts, t_avg, t_min, t_max, h_avg, h_min, h_max]` (the edge table `climate`).

**Settings** `GET /v1/settings` returns the full settings object (same names as `aedmon_config.json`, secrets sent only to the box that needs them); the edge applies it, restarts what is needed, and sends the new `settings_version` in the next heartbeat. Local edits on the box are reported, not silently overwritten.

**Commands** (returned in the heartbeat answer, each with an id, acknowledged by `POST /v1/commands/<id>` with ok and a short result): `restart`, `snapshot`, `test_alert`, `test_call`, `update {version}`, `apply_settings`.

**Edge to-do list** (small, can be built here first so the platform team can test against real data): sender thread with queue and backoff, enrollment script, settings sync, command handler, send the climate and call-log rows, a `central.enabled` setting and `central.url`, tests with a fake server. Offline behaviour must not change: the box keeps alerting by itself.

## 7. Data to start with
Tables: companies, sites, devices (id, key hash, version, profile), heartbeats (latest plus short history), events, expiry_items, alerts (acknowledged by, false-alarm flag), maintenance, call_lists, call_log, climate_minutes, users, roles, audit_log, settings_versions. Snapshots as files with links. See `central-system.md`. For 100+ cabinets, PostgreSQL; keep heartbeat history short (days) and events long (the retention rule is an open question).

## 8. Non-functional
- 100+ cabinets at one heartbeat per minute is small load; design for 1,000.
- An alert must reach a person within 2 minutes of the edge detecting a problem, and an offline alert within 15 minutes of the last heartbeat (5-minute heartbeat, 12-minute limit).
- The platform may be down without harming a cabinet: the edge works alone.
- The web app works on a phone, in light and dark mode, and is accessible (WCAG 2.1 AA, as the edge dashboard already is).

## 9. Suggested build order
1. Agree this API contract. Build a heartbeat receiver and database with three simulated cabinets.
2. Fleet page and the Offline alert (done when unplugging a box raises an alert within 15 minutes).
3. Edge: queue, heartbeat, events, enrollment (built here, tested on the real Pi).
4. Accounts, roles, audit log. Alert escalation.
5. Expiry and maintenance, reports, climate charts.
6. Central settings and commands. Call list and call log.
7. Staged updates, provisioning image, integrations.

## 10. Open questions for the owner
1. Where must the data live (country and provider) and how long is it kept?
2. Who answers the call-button calls, and which phone system or SIP provider is used for real numbers?
3. Which WhatsApp, SMS and email providers are live?
4. Which company systems must be connected first (customer records, invoicing, service desk, staff sign-in)?
5. Do customers log in to see their own cabinets (and see photos)?
6. How many cabinets in the first year, and in which countries?
7. UI reference: the owner will send a reference for the look of the new interface. The current edge dashboard (`ui/`, an "operations console") can be used as a starting point.


## Build status (4.11.0)
Built: fleet dashboard, site pages with contacts, photo, floor plan and snapshot gallery, snapshots uploaded to the platform (section 6 "Snapshots"), live sensor feed, maintenance log (basic), false-alarm flag, readings CSV, platform health. Owner decision A stays: 30-minute report plus urgent push (not a 5-minute heartbeat); a 60-second idle poll was added only so the live view can start. Clips are off by default to respect "snapshots only, no video leaves the box". Everything else in this file is still planned; see `roadmap.md`.
