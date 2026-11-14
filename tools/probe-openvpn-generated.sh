#!/bin/bash
# Real-server check up to the auth step: TLS must complete and the server must answer AUTH_FAILED for the dummy
# account. Needs openvpn 2.6, sudo and env VIRANET_OVPN_KEY_PASSPHRASE (written to a 0600 temp file, removed on exit).
# probe-gen.sh <generated.conf>: ics-openvpn generated config, only management lines removed, hosts -> DoH IPs.
set -u; umask 077
f="$1"; T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
printf '%s\n' "$VIRANET_OVPN_KEY_PASSPHRASE" > "$T/kp"; printf 'viranet-probe\nprobe-invalid\n' > "$T/auth"
cp "$f" "$T/c.conf"
for h in $(grep -oE '[a-z0-9]+\.novinland\.xyz' "$f" | sort -u); do
  ip=$(curl -s -m 10 "https://dns.google/resolve?name=$h&type=A" | python3 -c 'import sys,json;a=[x["data"] for x in json.load(sys.stdin).get("Answer",[]) if x["type"]==1];print(a[0] if a else "")')
  sed -i "s/$h/$ip/g" "$T/c.conf"; done
grep -v -E '^management' "$T/c.conf" > "$T/c2.conf"
timeout ${TO:-40} sudo /usr/sbin/openvpn --config "$T/c2.conf" --auth-user-pass "$T/auth" --askpass "$T/kp" \
  ${EXTRA:-} --route-noexec --ifconfig-noexec --pull-filter ignore redirect-gateway --auth-retry none --verb ${VERB:-3} > "$T/log" 2>&1
tls=no; af=no
grep -q -E 'Peer Connection Initiated|Control Channel: TLS' "$T/log" && tls=yes; grep -q AUTH_FAILED "$T/log" && af=yes
opt=$(grep -m1 -E 'Options error|Unrecognized option|WARNING: Ignoring' "$T/log" | cut -c1-200)
[ -n "${KEEPLOG:-}" ] && grep -v -i -E "BEGIN|END|^[A-Za-z0-9+/=]{40,}$" "$T/log" > "$KEEPLOG"
echo "$(basename $f)|tls=$tls|auth_failed=$af|${opt:-no option errors}"
