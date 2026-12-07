#!/bin/bash
# AED Central: set up a fresh cloud server (Ubuntu 22.04/24.04 or Debian 12) in one go.
#
#   sudo bash install-server.sh --domain aed.example.com --admin you@example.com --org "Think Health"
#   sudo bash install-server.sh --domain aed.example.com --restore /root/aed-data.tgz      (move the data from your PC)
#   sudo bash install-server.sh ... --dry-run                                                (only show what it would do)
#
# Before: rent the server, then point the domain's DNS "A" record at the server's IP address.
# It installs Python, git and Caddy (automatic HTTPS certificate), downloads the program to /opt/aed-central,
# writes /etc/aed-central/central_config.json, keeps the data in /var/lib/aed-central, starts the service
# (starts at boot, restarts on a crash, systemd watchdog), opens only ports 22, 80 and 443, and keeps
# daily database backups. Safe to run again: it keeps an existing configuration and database.
# Update later with:  sudo bash /opt/aed-central/deploy/update-server.sh
set -euo pipefail

REPO="https://github.com/thinkhealthcareandsafety/aed-monitor.git"
APP=/opt/aed-central
ETC=/etc/aed-central
DATA=/var/lib/aed-central
DOMAIN=""; ADMIN=""; ORG="My organisation"; RESTORE=""; DRY=0; FIREWALL=1; BRANCH=main

say() { printf '\n== %s\n' "$*"; }
run() { if [ "$DRY" = 1 ]; then echo "[dry-run] $*"; else "$@"; fi; }
die() { echo "ERROR: $*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --domain) DOMAIN="${2:-}"; shift ;;
    --admin) ADMIN="${2:-}"; shift ;;
    --org) ORG="${2:-}"; shift ;;
    --restore) RESTORE="${2:-}"; shift ;;
    --branch) BRANCH="${2:-}"; shift ;;
    --no-firewall) FIREWALL=0 ;;
    --dry-run) DRY=1 ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) die "unknown option $1 (see --help)" ;;
  esac
  shift
done

[ -n "$DOMAIN" ] || die "give the server's domain: --domain aed.example.com"
[[ "$DOMAIN" =~ ^[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] || die "--domain must be a plain host name like aed.example.com"
[ "$DRY" = 1 ] || [ "$(id -u)" = 0 ] || die "run as root: sudo bash $0 ..."
if [ -n "$RESTORE" ]; then [ -f "$RESTORE" ] || [ "$DRY" = 1 ] || die "restore file not found: $RESTORE"; fi
FRESH=0
if [ -z "$RESTORE" ] && [ ! -f "$DATA/central.db" ]; then
  FRESH=1
  [ -n "$ADMIN" ] || die "a new installation needs the first administrator: --admin you@example.com (or --restore FILE)"
fi

say "1. DNS check"
MYIP="$(curl -fsS -4 --max-time 8 https://api.ipify.org 2>/dev/null || true)"
DNSIP="$(getent ahostsv4 "$DOMAIN" 2>/dev/null | awk 'NR==1{print $1}' || true)"
echo "   this server: ${MYIP:-unknown}   $DOMAIN points to: ${DNSIP:-nothing yet}"
if [ -z "$DNSIP" ] || { [ -n "$MYIP" ] && [ "$MYIP" != "$DNSIP" ]; }; then
  echo "   WARNING: the domain does not point here yet. The site will work, but the HTTPS certificate"
  echo "   is fetched only once the DNS A record points to ${MYIP:-this server} (Caddy keeps retrying by itself)."
fi

say "2. Packages (Python, git, Caddy)"
export DEBIAN_FRONTEND=noninteractive
run apt-get update -qq
run apt-get install -y -qq python3 git curl ca-certificates sqlite3 >/dev/null
if ! command -v caddy >/dev/null; then
  if ! run apt-get install -y -qq caddy >/dev/null 2>&1; then           # not in Ubuntu 22.04: use Caddy's own repository
    run apt-get install -y -qq debian-keyring debian-archive-keyring apt-transport-https gnupg >/dev/null
    if [ "$DRY" = 1 ]; then echo "[dry-run] add the Caddy apt repository"
    else
      curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
      curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
    fi
    run apt-get update -qq
    run apt-get install -y -qq caddy >/dev/null
  fi
fi
PYV="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo 0)"
echo "   Python $PYV, $(caddy version 2>/dev/null | head -c 20 || echo 'Caddy (dry run)')"

say "3. Program in $APP"
id aedcentral >/dev/null 2>&1 || run useradd --system --home "$DATA" --shell /usr/sbin/nologin aedcentral
if [ -d "$APP/.git" ]; then run git -C "$APP" pull --ff-only
else run git clone --branch "$BRANCH" "$REPO" "$APP"; fi

say "4. Data in $DATA"
run mkdir -p "$ETC" "$DATA"
if [ -n "$RESTORE" ]; then
  if [ -f "$DATA/central.db" ]; then
    KEEP="$DATA.before-restore-$(date +%Y%m%d-%H%M%S)"
    echo "   existing data moved aside to $KEEP"
    run systemctl stop aed-central 2>/dev/null || true
    run mv "$DATA" "$KEEP"; run mkdir -p "$DATA"
  fi
  run tar -xzf "$RESTORE" -C "$DATA"
  if [ "$DRY" != 1 ]; then
    [ -f "$DATA/central.db" ] || die "the restore file has no central.db (make it with deploy\\windows\\export-data.cmd)"
    rm -f "$DATA/central.db-wal" "$DATA/central.db-shm"
    [ "$(sqlite3 "$DATA/central.db" 'PRAGMA integrity_check' 2>&1)" = ok ] || die "central.db in the restore file is damaged"
    echo "   restored: $(sqlite3 "$DATA/central.db" 'SELECT COUNT(*) FROM cabinets') cabinets, $(sqlite3 "$DATA/central.db" 'SELECT COUNT(*) FROM users') users"
  fi
fi
run chown -R aedcentral:aedcentral "$DATA"
run chmod 750 "$DATA"

say "5. Configuration $ETC/central_config.json"
if [ -f "$ETC/central_config.json" ]; then echo "   kept the existing file"
elif [ "$DRY" = 1 ]; then echo "[dry-run] write $ETC/central_config.json"
else
  cat > "$ETC/central_config.json" <<JSON
{
  "host": "127.0.0.1",
  "port": 8090,
  "data_dir": "$DATA",
  "trust_proxy": true,
  "allow_insecure": false,
  "backup_hours": 24,
  "backup_keep": 14,
  "self_watchdog": true,
  "smtp": {"host": "", "port": 587, "starttls": true, "user": "", "password": "", "from": "aed-central@$DOMAIN"}
}
JSON
  chgrp aedcentral "$ETC/central_config.json"; chmod 640 "$ETC/central_config.json"
fi
if [ "$FRESH" = 1 ]; then
  say "   first organisation and administrator"
  run runuser -u aedcentral -- python3 "$APP/aedcentral.py" --config "$ETC/central_config.json" --init --org "$ORG" --admin "$ADMIN"
fi

say "6. Service (starts at boot, restarts on a crash, watchdog)"
run install -m 644 "$APP/deploy/aed-central.service" /etc/systemd/system/aed-central.service
run systemctl daemon-reload
run systemctl enable aed-central >/dev/null 2>&1
run systemctl restart aed-central

say "7. HTTPS with Caddy for $DOMAIN"
if [ "$DRY" = 1 ]; then echo "[dry-run] write /etc/caddy/Caddyfile for $DOMAIN"
else
  [ -f /etc/caddy/Caddyfile ] && ! grep -q "AED Central" /etc/caddy/Caddyfile && cp /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.before-aed"
  sed "s/central.example.com/$DOMAIN/; 1s/^/# AED Central\n/" "$APP/deploy/Caddyfile.example" > /etc/caddy/Caddyfile
fi
run systemctl enable caddy >/dev/null 2>&1
run systemctl reload-or-restart caddy

if [ "$FIREWALL" = 1 ]; then
  say "8. Firewall: only SSH, HTTP and HTTPS"
  run apt-get install -y -qq ufw >/dev/null
  SSHP="$(ss -tlnpH 2>/dev/null | awk '/sshd/ {split($4,a,":"); print a[length(a)]; exit}' || true)"
  run ufw allow "${SSHP:-22}/tcp" >/dev/null
  run ufw allow 80/tcp >/dev/null
  run ufw allow 443/tcp >/dev/null
  run ufw --force enable >/dev/null
  echo "   allowed: ${SSHP:-22} (SSH), 80, 443. The server's own port 8090 stays closed."
fi

say "9. Check"
if [ "$DRY" != 1 ]; then
  ok=0
  for _ in $(seq 1 20); do
    curl -fsS --max-time 3 http://127.0.0.1:8090/healthz >/dev/null 2>&1 && { ok=1; break; }
    sleep 1
  done
  [ "$ok" = 1 ] && echo "   AED Central answers locally." || { echo "   AED Central does not answer. Look at: journalctl -u aed-central -n 50"; exit 1; }
fi

cat <<TXT

Done.
  Open:       https://$DOMAIN   (the certificate can take a minute after DNS points here)
  Log:        journalctl -u aed-central -f
  Update:     sudo bash $APP/deploy/update-server.sh
  Backups:    $DATA/backups (daily). Also turn on your provider's automatic server snapshots.
  E-mail:     fill "smtp" in $ETC/central_config.json, then: sudo systemctl restart aed-central
TXT
[ "$FRESH" = 1 ] && echo "  First login: $ADMIN with the password printed above. Change it after logging in."
if [ -n "$RESTORE" ]; then
  echo "  Moved data: log in with your usual account. Then on the OLD server: Configuration > Commands >"
  echo "  choose all cabinets > \"Move to a new server…\" > https://$DOMAIN"
fi
