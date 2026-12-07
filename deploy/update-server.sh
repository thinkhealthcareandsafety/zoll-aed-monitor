#!/bin/bash
# AED Central: install the newest version on the cloud server.   sudo bash /opt/aed-central/deploy/update-server.sh
# The database upgrades itself on start. If the new version does not answer, the previous one is put back.
set -euo pipefail
APP=/opt/aed-central
[ "$(id -u)" = 0 ] || { echo "run as root: sudo bash $0"; exit 1; }
prev="$(git -C "$APP" rev-parse HEAD)"
git -C "$APP" pull --ff-only
now="$(git -C "$APP" rev-parse HEAD)"
[ "$prev" != "$now" ] || { echo "Already the newest version."; exit 0; }
install -m 644 "$APP/deploy/aed-central.service" /etc/systemd/system/aed-central.service
systemctl daemon-reload
systemctl restart aed-central
for _ in $(seq 1 20); do
  if curl -fsS --max-time 3 http://127.0.0.1:8090/healthz >/dev/null 2>&1; then
    echo "Updated: $(git -C "$APP" log -1 --format='%h %s')"; exit 0
  fi
  sleep 1
done
echo "The new version does not answer: going back to ${prev:0:7}."
git -C "$APP" reset --hard "$prev"
systemctl restart aed-central
exit 1
