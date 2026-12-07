#!/bin/bash
# Tests for provision/kit/aed-kit/aed-firstboot.sh (no Pi needed):   bash tests/test_firstboot.sh
set -u
HERE="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPT="$HERE/provision/kit/aed-kit/aed-firstboot.sh"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
PASS=0; FAIL=0
ok()   { PASS=$((PASS+1)); echo "ok   $1"; }
bad()  { FAIL=$((FAIL+1)); echo "FAIL $1"; }
eq()   { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$3', got '$2')"; fi; }
has()  { if echo "$2" | grep -q -- "$3"; then ok "$1"; else bad "$1 (missing '$3')"; fi; }
hasnt(){ if echo "$2" | grep -q -- "$3"; then bad "$1 (found '$3')"; else ok "$1"; fi; }

mkdir -p "$T/kit"
cat > "$T/kit/aed-provision.json" <<'JSON'
{"user": "root", "hostname_prefix": "cab", "site": {"name": "Reception AED", "location": "Pune HQ"},
 "options": {"i2s_mic": true, "daily_backup": true, "hardware_watchdog": false},
 "tailscale": {"authkey": "tskey-secret-123"}, "central": {"url": "", "enrollment_token": "tok-456"}}
JSON
echo "private key text" > "$T/kit/deploy_key"
export AED_KIT="$T/kit" AED_DONE="$T/done" AED_LOG="$T/log" AED_SERIAL="10000000a1b2c3d4"

# ---- functions (the script is loaded without running it)
AED_SOURCE_ONLY=1 . "$SCRIPT"
eq "cfg: nested value"            "$(cfg site.name)" "Reception AED"
eq "cfg: true prints 1"           "$(cfg options.i2s_mic)" "1"
eq "cfg: false gives the default" "$(cfg options.hardware_watchdog x)" "x"
eq "cfg: missing gives the default" "$(cfg nothing.here fallback)" "fallback"
eq "cfg: daily_backup default 1 when set" "$(cfg options.daily_backup 0)" "1"
eq "serial6 takes the last 6"     "$(serial6)" "b2c3d4"
eq "serial6 is 6 characters"      "$(serial6 | tr -d '\n' | wc -c)" "6"
eq "host name = prefix-serial6"   "$(make_hostname)" "cab-$(serial6)"
echo '{"hostname": "fixed-name"}' > "$T/other.json"; ( CFG="$T/other.json"; eq "fixed host name wins" "$(make_hostname)" "fixed-name" )

# ---- strip_secrets
DRY=0; strip_secrets
[ ! -f "$T/kit/deploy_key" ] && ok "deploy key removed" || bad "deploy key still there"
has   "Tailscale key blanked"      "$(cat "$CFG")" "used and removed"
hasnt "Tailscale key gone"         "$(cat "$CFG")" "tskey-secret-123"
has   "enrollment token blanked"   "$(cat "$CFG")" "(used and removed)"
has   "other settings kept"        "$(cat "$CFG")" "Reception AED"

# ---- s_settings: merges site and microphone into aedmon_config.json without losing other settings
mkdir -p "$T/home/aed-monitor"; echo '{"web": {"port": 8081}, "alerts": {"min_level": "critical"}}' > "$T/home/aed-monitor/aedmon_config.json"
USER_NAME=root; UHOME="$T/home"; DRY=0; s_settings
J="$(cat "$T/home/aed-monitor/aedmon_config.json")"
has "site name written"            "$J" "Reception AED"
has "location written"             "$J" "Pune HQ"
has "microphone device set"        "$J" "sndrpigooglevoi"
has "existing port kept"           "$J" "8081"
has "existing alert level kept"    "$J" "critical"
eq  "config file mode 600"         "$(stat -c %a "$T/home/aed-monitor/aedmon_config.json")" "600"

# ---- whole script, dry run (changes nothing)
cat > "$T/kit/aed-provision.json" <<'JSON'
{"user": "root", "hostname_prefix": "cab", "site": {"name": "Reception AED", "location": "Pune HQ"},
 "options": {"i2s_mic": true, "daily_backup": true}, "tailscale": {"authkey": "tskey-abc"}}
JSON
echo "private key text" > "$T/kit/deploy_key"
OUT="$(bash "$SCRIPT" --dry-run 2>&1)"
has "dry run: result OK"            "$OUT" "Result: OK"
has "dry run: host name step"       "$OUT" "host name: cab-"
has "dry run: clone step"           "$OUT" "git clone"
has "dry run: installer options"    "$OUT" "install-pi.sh options: --daily-backup --i2s-mic"
has "dry run: Tailscale step"       "$OUT" "tailscale up --authkey=(hidden)"
hasnt "dry run: key never printed"  "$OUT" "tskey-abc"
[ -f "$T/kit/deploy_key" ] && ok "dry run kept the deploy key" || bad "dry run removed the deploy key"
[ ! -f "$AED_DONE" ] && ok "dry run did not mark as provisioned" || bad "dry run marked as provisioned"

# ---- central registration (enrolment code)
cat > "$T/kit/aed-provision.json" <<'JSON'
{"user": "root", "central": {"url": "https://central.example", "enrollment_token": "aede_secretcode"}}
JSON
OUT="$(bash "$SCRIPT" --dry-run 2>&1)"
has "dry run: registers with central" "$OUT" "aedmon.py --enroll https://central.example --token (hidden)"
hasnt "dry run: code never printed"  "$OUT" "aede_secretcode"
echo '{"user": "root", "central": {"url": "https://central.example", "enrollment_token": "(used and removed)"}}' > "$T/kit/aed-provision.json"
OUT="$(bash "$SCRIPT" --dry-run 2>&1)"
has "used code: registration skipped" "$OUT" "no enrolment code: skipped"

# ---- guard against running twice
touch "$AED_DONE"
OUT="$(bash "$SCRIPT" --dry-run 2>&1)"
has "second run does nothing"       "$OUT" "Already provisioned"
rm -f "$AED_DONE"

# ---- missing settings file: defaults
rm -f "$T/kit/aed-provision.json"
OUT="$(bash "$SCRIPT" --dry-run 2>&1)"
has "missing json: uses defaults"   "$OUT" "not found: using defaults"
has "missing json: host name aed-"  "$OUT" "host name: aed-"
has "no Tailscale key: skipped"     "$OUT" "no Tailscale key given"

echo; echo "passed: $PASS   failed: $FAIL"
[ "$FAIL" = 0 ]
