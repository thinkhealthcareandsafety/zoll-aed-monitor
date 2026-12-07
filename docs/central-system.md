# Central system design

**Status:** a first version is built (4.10.0): see [central-server.md](central-server.md) for what exists, how to deploy it and where it differs from this design. Not yet built: call list and call log, maintenance log, staged updates, two-factor login.

Goal: one place to see every cabinet: status, last seen, pads and battery days left, alerts, maintenance, calls.

## Parts
Pi agent (heartbeat every 30 to 60 s, queues when offline) -> central API (device key check) -> database -> fleet dashboard, rule engine, alert and call service, users and roles, update manager.

## Data path
- Cabinets send heartbeats over normal HTTPS with their own secret key.
- Tailscale is for admin and support only (server login, live camera, updates). The database is never public.
- A cabinet with no heartbeat for about 3 minutes is marked Offline and alerts.
- Each Pi keeps its own SQLite log as a local buffer.

## Tables
companies, sites, devices, heartbeats, events, expiry_items, alerts (with acknowledged-by and false-alarm flag), maintenance, call_lists, call_log, users, roles, audit_log; snapshots as files with links.

## Emergency call flow
Hold-to-press button -> baresip calls the company's own team (security desk, first-aid lead, facility manager) in order with a timeout; an alert goes out at the same time. The code refuses to dial 999, 112, 108 or 994. If nobody answers, the cabinet plays a message and alerts.

## Build order
1. Heartbeat and database (3 simulated sites)  2. Fleet page and offline alert  3. Expiry and maintenance  4. False-alarm flag and weekly report  5. Users, roles, audit log  6. Call list and log  7. Staged updates
