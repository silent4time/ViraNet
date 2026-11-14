#!/usr/bin/env bash
# Reproduces the 0.4.6 "connected but no traffic" bug with desktop OpenVPN 2.6 against a local server that pushes
# like MikroTik RouterOS (topology subnet + ifconfig, route-gateway = PPP local-address, or none). Throwaway test
# CA/certs only; runs in a private network namespace; needs sudo + /usr/sbin/openvpn. Prints the route OpenVPN hands
# to the platform: 0.4.6 "vpn_gateway" -> outside gateway / undefined; 0.4.7 -> 255.255.255.255 (always in the VPN).
set -u; D=$(mktemp -d); trap 'sudo pkill -f "$D/srv.conf" 2>/dev/null; sudo ip netns del vlab 2>/dev/null; rm -rf "$D"' EXIT; cd "$D"
openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.crt -days 1 -subj /CN=labca 2>/dev/null
for n in server client; do openssl req -newkey rsa:2048 -nodes -keyout $n.key -out $n.csr -subj /CN=$n 2>/dev/null; done
printf 'extendedKeyUsage=serverAuth\nkeyUsage=digitalSignature,keyEncipherment\n' > s.ext; printf 'extendedKeyUsage=clientAuth\n' > c.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out server.crt -days 1 -extfile s.ext 2>/dev/null
openssl x509 -req -in client.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out client.crt -days 1 -extfile c.ext 2>/dev/null
printf '#!/bin/sh\nenv | grep -E "^(route_(network|netmask|gateway)_[0-9]+|ifconfig_local|ifconfig_netmask|foreign_option_[0-9]+)=" | sort > "$OUT"\n' > up.sh; chmod +x up.sh
sudo ip netns add vlab; sudo ip -n vlab link set lo up
srv() { printf 'mode server\ntls-server\ndev tun\nproto udp\nport 11941\nlocal 127.0.0.1\ntopology subnet\nifconfig 10.20.0.1 255.255.255.0\nifconfig-pool 10.20.0.5 10.20.0.50 255.255.255.0\npush "topology subnet"\n%s\npush "redirect-gateway def1"\nca %s/ca.crt\ncert %s/server.crt\nkey %s/server.key\ndh none\ndata-ciphers AES-128-CBC\nverb 1\n' "$1" "$D" "$D" "$D" > srv.conf; }
cli() { printf 'client\ndev tun\nproto udp\nremote 127.0.0.1 11941\nnobind\nca %s/ca.crt\ncert %s/client.crt\nkey %s/client.key\nremote-cert-tls server\ndata-ciphers AES-128-CBC\ndata-ciphers-fallback AES-128-CBC\nroute-noexec\nifconfig-noexec\nscript-security 2\nroute-up %s/up.sh\nverb 3\n%s\n' "$D" "$D" "$D" "$D" "$1" > cli.conf; }
run() { sudo ip netns exec vlab /usr/sbin/openvpn --config "$D/srv.conf" >/dev/null 2>&1 & sleep 1
  sudo ip netns exec vlab timeout 10 /usr/sbin/openvpn --config "$D/cli.conf" --setenv OUT "$D/env" > cli.log 2>&1
  sudo pkill -f "$D/srv.conf"; sleep 1; echo "== $1"; grep -E "PUSH_REPLY|vpn_gateway undefined|Initialization Sequence" cli.log | sed -E "s/^.*(PUSH_REPLY|vpn_gateway|Initialization)/\1/"
  sudo cat "$D/env" 2>/dev/null | grep -E "route_|ifconfig"; sudo rm -f "$D/env"; }
OLD='route 0.0.0.0 0.0.0.0 vpn_gateway'
NEW=$'pull-filter ignore "redirect-gateway"\npull-filter ignore "ifconfig-ipv6"\npull-filter ignore "route-ipv6"\nroute 0.0.0.0 0.0.0.0 255.255.255.255'
srv 'push "route-gateway 10.10.0.1"'; cli "$OLD"; run "0.4.6, route-gateway outside the client subnet"
cli "$NEW"; run "0.4.7, same server"
srv ''; cli "$OLD"; run "0.4.6, no route-gateway pushed"
cli "$NEW"; run "0.4.7, same server"
