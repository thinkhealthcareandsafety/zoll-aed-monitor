#!/bin/bash
# AED Monitor: the automatic FIRST START of a new Pi.
#
# Runs once, as root, started by cloud-init (see ../user-data). It reads aed-provision.json (same folder) and then:
#   1. gives the Pi its own host name (prefix + last 6 characters of its serial number)
#   2. waits for the internet
#   3. downloads the AED Monitor program from GitHub (with the read-only deploy key from this folder)
#   4. writes the site settings and runs install-pi.sh (packages, service, watchdogs, backup timer, I2S microphone)
#   5. joins Tailscale with the auth key (optional)
#   5b. registers with AED Central with the enrolment code (optional), so the cabinet appears on the dashboard
#   6. removes the secrets from this folder, writes STATUS.txt next to it, and reboots
#
#   aed-firstboot.sh --dry-run     only show what it would do (changes nothing)
#   aed-firstboot.sh --no-reboot   do everything except the final reboot
#
# Log: /var/log/aed-firstboot.log (a copy is put next to this file at the end, so you can read it on the PC).
# Safe to run again: it stops at once when /var/lib/aed-provisioned exists.
set -u

KIT="${AED_KIT:-/boot/firmware/aed-kit}"
CFG="$KIT/aed-provision.json"
DONE="${AED_DONE:-/var/lib/aed-provisioned}"
LOG="${AED_LOG:-/var/log/aed-firstboot.log}"
DRY=0; REBOOT=1
FAILED=""

log() { echo "$(date +%T) $*" | tee -a "$LOG"; }
run() { if [ "$DRY" = 1 ]; then log "[dry-run] $*"; else "$@"; fi; }

# cfg KEY [DEFAULT]: one value from aed-provision.json ("a.b" for nested); true prints 1; empty, false or missing gives DEFAULT
cfg() {
  python3 - "$CFG" "$1" "${2:-}" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    d = {}
v = d
for k in sys.argv[2].split("."):
    v = v.get(k) if isinstance(v, dict) else None
if v is True:
    print("1")
elif v in (None, False, ""):
    print(sys.argv[3])
else:
    print(v)
PY
}

# serial6: the last 6 characters of the Pi's serial number (AED_SERIAL overrides, for tests)
serial6() {
  local s="${AED_SERIAL:-$(awk '/^Serial/{print $3}' /proc/cpuinfo 2>/dev/null)}"
  [ -n "$s" ] || s="000000$(date +%s)"
  echo "${s: -6}"
}

make_hostname() {
  local fixed prefix
  fixed="$(cfg hostname)"
  if [ -n "$fixed" ]; then echo "$fixed"; return; fi
  prefix="$(cfg hostname_prefix aed)"
  echo "${prefix}-$(serial6)"
}

# strip_secrets: remove what must not stay on the (removable) boot partition
strip_secrets() {
  if [ -f "$KIT/deploy_key" ]; then
    if [ "$DRY" = 1 ]; then log "[dry-run] remove $KIT/deploy_key"; else shred -u "$KIT/deploy_key" 2>/dev/null || rm -f "$KIT/deploy_key"; fi
  fi
  if [ -f "$CFG" ]; then
    if [ "$DRY" = 1 ]; then log "[dry-run] blank the Tailscale key and enrollment token in $CFG"
    else python3 - "$CFG" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p))
for a, b in (("tailscale", "authkey"), ("central", "enrollment_token")):
    if isinstance(d.get(a), dict) and d[a].get(b):
        d[a][b] = "(used and removed)"
json.dump(d, open(p, "w"), indent=2)
PY
    fi
  fi
}

step() {   # step "name" command...   a failed step is recorded; the others still run
  local name="$1"; shift
  log "== $name"
  if "$@"; then log "   ok: $name"; else log "   FAILED: $name"; FAILED="$FAILED $name"; return 1; fi
}

# ---------------------------------------------------------------- steps
s_hostname() {
  NAME="$(make_hostname)"
  log "   host name: $NAME"
  run hostnamectl set-hostname "$NAME" || return 1
  if [ "$DRY" != 1 ]; then
    grep -q "127.0.1.1" /etc/hosts && sed -i "s/^127.0.1.1.*/127.0.1.1\t$NAME/" /etc/hosts || echo -e "127.0.1.1\t$NAME" >> /etc/hosts
  fi
}

s_network() {
  [ "$DRY" = 1 ] && { log "[dry-run] wait up to 5 minutes for the internet"; return 0; }
  local i
  for i in $(seq 60); do
    if getent hosts github.com >/dev/null 2>&1; then log "   internet is up"; return 0; fi
    sleep 5
  done
  log "   no internet after 5 minutes"
  return 1
}

s_clone() {
  local repo branch uhome
  repo="$(cfg repo git@github.com:thinkhealthcareandsafety/zoll-aed-monitor.git)"
  branch="$(cfg branch main)"
  uhome="$(getent passwd "$USER_NAME" | cut -d: -f6)"
  [ -n "$uhome" ] || { log "   user $USER_NAME does not exist"; return 1; }
  UHOME="$uhome"
  if [ -d "$uhome/aed-monitor/.git" ]; then log "   program already downloaded"; return 0; fi
  if [ -f "$KIT/deploy_key" ]; then
    run install -d -m 700 -o "$USER_NAME" -g "$USER_NAME" "$uhome/.ssh"
    run install -m 600 -o "$USER_NAME" -g "$USER_NAME" "$KIT/deploy_key" "$uhome/.ssh/aed_deploy"
    if [ "$DRY" = 1 ]; then log "[dry-run] add the github.com entry to $uhome/.ssh/config"
    elif ! grep -q "aed_deploy" "$uhome/.ssh/config" 2>/dev/null; then
      printf 'Host github.com\n  HostName ssh.github.com\n  Port 443\n  User git\n  IdentityFile ~/.ssh/aed_deploy\n  StrictHostKeyChecking accept-new\n' >> "$uhome/.ssh/config"
      chown "$USER_NAME:$USER_NAME" "$uhome/.ssh/config"; chmod 600 "$uhome/.ssh/config"
    fi
  fi
  run runuser -u "$USER_NAME" -- git clone --branch "$branch" "$repo" "$uhome/aed-monitor"
}

s_settings() {   # site name and place, and the microphone, merged into aedmon_config.json (never overwrites other settings)
  local app="$UHOME/aed-monitor" site loc i2s
  site="$(cfg site.name)"; loc="$(cfg site.location)"; i2s="$(cfg options.i2s_mic)"
  if [ -f "$KIT/aedmon_config.json" ]; then
    run install -m 600 -o "$USER_NAME" -g "$USER_NAME" "$KIT/aedmon_config.json" "$app/aedmon_config.json"
  fi
  [ -n "$site$loc$i2s" ] || return 0
  if [ "$DRY" = 1 ]; then log "[dry-run] write site '$site' / '$loc' (microphone: ${i2s:-no}) into $app/aedmon_config.json"; return 0; fi
  python3 - "$app/aedmon_config.json" "$site" "$loc" "$i2s" <<'PY'
import json, os, sys
p, site, loc, i2s = sys.argv[1:5]
try:
    d = json.load(open(p))
except Exception:
    d = {}
if site or loc:
    d.setdefault("site", {})
    if site: d["site"]["name"] = site
    if loc: d["site"]["location"] = loc
if i2s:
    d.setdefault("audio", {}).update({"enabled": True, "device": "plughw:CARD=sndrpigooglevoi,DEV=0", "min_rms": 30})
fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump(d, f, indent=2)
os.chmod(p, 0o600)                      # the file holds keys: always owner-only, even if it existed before
PY
  chown "$USER_NAME:$USER_NAME" "$app/aedmon_config.json"
}

s_install() {
  local opts=""
  [ "$(cfg options.daily_backup 1)" = 1 ] && opts="$opts --daily-backup"
  [ "$(cfg options.i2s_mic)" = 1 ] && opts="$opts --i2s-mic"
  [ "$(cfg options.hardware_watchdog)" = 1 ] && opts="$opts --hardware-watchdog"
  [ "$(cfg options.power_guard)" = 1 ] && opts="$opts --power-guard"
  log "   install-pi.sh options:${opts:- (none)}"
  # shellcheck disable=SC2086
  run runuser -u "$USER_NAME" -- bash -c "cd '$UHOME/aed-monitor' && ./install-pi.sh $opts"
}

s_tailscale() {
  local key host
  key="$(cfg tailscale.authkey)"
  [ -n "$key" ] || { log "   no Tailscale key given: skipped (sign in later with: sudo tailscale up)"; return 0; }
  host="$(cfg tailscale.hostname "$(hostname)")"
  if [ "$DRY" = 1 ]; then log "[dry-run] install Tailscale and run: tailscale up --authkey=(hidden) --hostname=$host"; return 0; fi
  command -v tailscale >/dev/null || curl -fsSL https://tailscale.com/install.sh | sh || return 1
  tailscale up --authkey="$key" --hostname="$host" || return 1
  if [ "$(cfg options.secure_access)" = 1 ]; then
    runuser -u "$USER_NAME" -- bash -c "cd '$UHOME/aed-monitor' && ./secure-access.sh on" || return 1
  fi
}

s_register() {   # link this Pi to AED Central with the one-time enrolment code (Configuration > cabinet > Create enrolment code)
  local url tok app n
  url="$(cfg central.url)"
  tok="$(cfg central.enrollment_token)"
  [ -n "$url" ] || { log "   no central system configured: skipped"; return 0; }
  case "$tok" in ""|"(used and removed)")
    log "   no enrolment code: skipped (link later on the Pi: python3 aedmon.py --enroll $url --token CODE)"; return 0 ;;
  esac
  app="$UHOME/aed-monitor"
  if [ "$DRY" = 1 ]; then log "[dry-run] in $app run: python3 aedmon.py --enroll $url --token (hidden)"; return 0; fi
  [ -f "$app/aedmon.py" ] || { log "   the program is not installed: cannot register"; return 1; }
  for n in 1 2 3 4 5; do              # the network or Tailscale may need a moment after joining
    if runuser -u "$USER_NAME" -- env AED_TOKEN="$tok" AED_URL="$url" bash -c 'cd "$0" && python3 aedmon.py --enroll "$AED_URL" --token "$AED_TOKEN"' "$app" >>"$LOG" 2>&1; then
      log "   registered with $url"
      return 0
    fi
    log "   registration try $n failed; waiting 20 s"
    sleep 20
  done
  return 1
}

main() {
  case "${1:-}" in --dry-run) DRY=1 ;; --no-reboot) REBOOT=0 ;; esac
  [ "${2:-}" = "--no-reboot" ] && REBOOT=0
  mkdir -p "$(dirname "$LOG")" 2>/dev/null || true
  if [ -f "$DONE" ]; then echo "Already provisioned ($DONE exists): nothing to do."; return 0; fi
  [ "$DRY" = 1 ] || [ "$(id -u)" = 0 ] || { echo "Run as root (sudo), or use --dry-run."; return 1; }
  log "AED Monitor first start (kit: $KIT)"
  [ -f "$CFG" ] || log "   note: $CFG not found: using defaults"
  USER_NAME="$(cfg user aed)"; UHOME=""
  step "host name" s_hostname
  step "internet" s_network
  step "download the program" s_clone && {
    step "settings" s_settings
    step "install" s_install
  }
  step "Tailscale" s_tailscale
  step "central registration" s_register
  strip_secrets
  if [ -z "$FAILED" ]; then RESULT="OK"; else RESULT="FAILED:$FAILED"; fi
  log "Result: $RESULT"
  if [ "$DRY" != 1 ]; then
    echo "$RESULT $(date -Is) host $(hostname)" > "$KIT/STATUS.txt" 2>/dev/null || true
    cp "$LOG" "$KIT/firstboot.log" 2>/dev/null || true
    [ -z "$FAILED" ] && touch "$DONE"
    if [ "$REBOOT" = 1 ] && [ -z "$FAILED" ]; then log "Rebooting in 10 seconds (needed for the microphone and the watchdogs)"; sleep 10; reboot; fi
  fi
}

if [ "${AED_SOURCE_ONLY:-}" != 1 ]; then main "$@"; fi
