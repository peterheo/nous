#!/bin/sh
# Egress isolation for the firecrawl compose network (br-firecrawl,
# 172.28.0.0/24). Firecrawl fetches arbitrary URLs server-side, so every
# private, tailnet/CGNAT, link-local, and host-directed destination must be
# unreachable from its containers while public egress stays open. Installed
# as the firecrawl-isolation systemd unit so rules survive reboot; safe to
# re-run (every rule is checked before insert).
#
# Two traversal paths matter:
#  - container -> any host-local address is delivered via INPUT: allow only
#    reply traffic (the published 127.0.0.1:3002 port), drop new connections;
#  - container -> routed destinations traverse DOCKER-USER: drop private,
#    CGNAT (tailnet), and link-local ranges; intra-subnet traffic RETURNs
#    first so the compose services keep talking to each other.
# The compose network is IPv4-only, so no v6 rules are needed.
set -eu

SUBNET=172.28.0.0/24
BRIDGE=br-firecrawl

ensure_input() {
  iptables -C INPUT "$@" 2>/dev/null || iptables -I INPUT 1 "$@"
}
ensure_docker_user() {
  iptables -C DOCKER-USER "$@" 2>/dev/null || iptables -I DOCKER-USER 1 "$@"
}

ensure_input -i "$BRIDGE" -j DROP
ensure_input -i "$BRIDGE" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT

for dst in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16; do
  ensure_docker_user -s "$SUBNET" -d "$dst" -j DROP
done
ensure_docker_user -s "$SUBNET" -d "$SUBNET" -j RETURN
