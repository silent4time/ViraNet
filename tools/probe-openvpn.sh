#!/bin/bash
# Real-server check up to the auth step: TLS must complete and the server must answer AUTH_FAILED for the dummy
# account. Needs openvpn 2.6, sudo and env VIRANET_OVPN_KEY_PASSPHRASE (written to a 0600 temp file, removed on exit).
# Usage: probe.sh <ovpn> [label]  -- runs openvpn up to auth with dummy creds; never prints secrets.
set -u
umask 077
f="$1"; label="${2:-$(basename "$f")}"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
printf '%s\n' "$VIRANET_OVPN_KEY_PASSPHRASE" > "$T/kp"
printf 'viranet-probe\nprobe-invalid\n' > "$T/auth"
read -r _ host port proto < <(grep -m1 -E '^remote ' "$f")
ip=$(curl -s -m 10 "https://dns.google/resolve?name=$host&type=A" | python3 -c 'import sys,json;a=[x["data"] for x in json.load(sys.stdin).get("Answer",[]) if x["type"]==1];print(a[0] if a else "")')
proto=${proto:-$(grep -m1 -E '^proto ' "$f" | awk '{print $2}')}
c=$(grep -m1 -E '^cipher ' "$f" | awk '{print toupper($2)}')
sed -E "s/^remote .*/remote $ip $port $proto/" "$f" | grep -v -E '^(auth-user-pass|askpass)\b' > "$T/c.ovpn"
dc="AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305"; extra=()
if [ -n "$c" ]; then case ":$dc:" in *":$c:"*) ;; *) dc="$dc:$c";; esac
  case "$c" in AES-256-GCM|AES-128-GCM|CHACHA20-POLY1305|BF-CBC|NONE) ;; *) extra=(--data-ciphers-fallback "$c");; esac; fi
timeout ${TO:-40} sudo /usr/sbin/openvpn --config "$T/c.ovpn" --dev tun --nobind ${EXTRA_OPTS:-} --auth-user-pass "$T/auth" --askpass "$T/kp" \
  --data-ciphers "$dc" "${extra[@]}" --route-noexec --ifconfig-noexec --pull-filter ignore redirect-gateway \
  --auth-retry none --connect-retry-max 1 --verb 3 > "$T/log" 2>&1
tls=no; af=no
grep -q -E 'Peer Connection Initiated|Control Channel: TLS' "$T/log" && tls=yes
grep -q 'AUTH_FAILED' "$T/log" && af=yes
fail=$(grep -m1 -i -E 'error|fail|refused|cannot|unable|timeout|exiting' "$T/log" | grep -v AUTH_FAILED | cut -c1-200)
echo "$label|$host=$ip|$port/$proto|cipher=$c|tls=$tls|auth_failed=$af|$fail"
[ -n "${KEEPLOG:-}" ] && grep -v -i -E 'BEGIN|END|^[A-Za-z0-9+/=]{40,}$' "$T/log" > "$KEEPLOG"
