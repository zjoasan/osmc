# nsvpn – Milestone 1 spec (variant A: OSMC, kernel 4.9)

As of 2026-11-09

## Purpose and scope

nsvpn lets an OSMC device send chosen apps, domains and IP ranges through a VPN while everything else, including local files and the LAN, goes direct. It can also run the other way: everything through the VPN except a list of exceptions.

It builds on the existing VPN module (`script.module.osmcsetting.vpn`), which keeps owning profiles and protocols. nsvpn adds network namespaces, routing policy and DNS handling on top.

Two variants are built from one source tree:

- **Variant A (this spec):** current OSMC on the Vero V, kernel 4.9, legacy iptables, connman 1.41.
- **Variant B (later):** OSMC on Trixie with kernel 5.15, nftables. Same routing core, different firewall backend.

This spec defines variant A completely and marks only where variant B differs.

## Platform baseline

Variant A rests on kernel routing tables and legacy iptables, because the 4.9 kernel has no ipset and cannot use nftables for routing marks or NAT. Every fact below was verified on the dev Vero V with `tools/nsvpn-discover.sh`.

| Area | Verified on the device | Consequence for variant A |
| --- | --- | --- |
| Kernel | 4.9.269-67-osmc, aarch64, config in `/boot` | Same kernel expected until the 5.15 work lands |
| Userland | armhf (32-bit), Kodi 21 ARM 32-bit | Package is `Architecture: all`; nothing compiled |
| Debian base | Bullseye from `archive.debian.org` and `apt.osmc.tv` | Write for Python 3.9 and deb11 versions in `Depends:` |
| Namespaces, veth | Work | Core mechanism available |
| WireGuard | Kernel module works; `wireguard-tools` 1.0.20210223 | No `wireguard-go` needed |
| OpenVPN | 2.6.3 installed | Runs inside a namespace |
| Policy routing | `ip rule` with fwmark, multiple tables, IPv6 tables | Destination selection by routing tables |
| ipset | Not in kernel (`CONFIG_IP_SET` not set) | No ipset, no dnsmasq `ipset=` |
| nftables | Tables and sets work; route chains and NAT fail | Not usable for variant A |
| Legacy iptables | MARK, CONNMARK, owner, conntrack, MASQUERADE, DNAT, REJECT | Used for NAT, kill switch and DNS redirect |
| ip6tables | mangle, NAT (module), REJECT (module) | IPv6 handled the same way as IPv4 |
| connman | 1.41 (`armv7-connman-osmc 1.41-2`), dnsproxy on 127.0.0.1:53 and [::1]:53 | No `ResolvConf=`; DNS redirected by DNAT |
| connman config | `/etc/connman.conf`, blacklist `vmnet,vboxnet,virbr,ifb,docker,veth`, tethering enabled | Our interfaces start with `veth`; tethering NAT coexists |
| dnsmasq | 2.85, no nftset | Not used; nsvpn ships its own DNS forwarder |

## Responsibility split

The VPN manager decides how to connect; the namespace manager decides what uses the connection. Neither reaches into the other's files.

| | VPN manager (existing module) | Namespace manager (nsvpn) |
| --- | --- | --- |
| Owns | Profiles: protocol, keys, server, credentials | Bindings: which namespace uses which profile, routing policy, rules |
| Files | `/etc/openvpn/client/osmcvpn-*`, `/etc/wireguard/osmcwg*.conf`, `/etc/osmc-vpn/profiles.json` | `/etc/osmc-vpn/routing.json`, `/run/nsvpn/` |
| Runs | Whole-device tunnels (`wg-quick@`, `openvpn-client@`) | Namespace tunnels (`nsvpn@<ns>`), DNS forwarder (`nsvpn-dns`) |
| UI | Existing OpenVPN and WireGuard tabs | New Routing tab in the same My OSMC module |

Each profile gets a **Mode** setting:

- **Whole device:** today's behaviour, unchanged. At most one profile active, as now.
- **Namespace:** the profile is never started by `wg-quick` or `openvpn-client@`. nsvpn reads the profile file and starts it inside the namespace bound to it.

A profile in namespace mode can be bound to exactly one namespace. Several namespace profiles can be up at the same time. A whole-device tunnel and namespace tunnels must not run together in variant A; the helper refuses the combination with a clear message.

## Namespace model

Each namespace is a numbered slot `N` (0 to 15) holding one VPN tunnel, a veth link to the host, its own DNS and a default-drop firewall. The user-facing name ("Sweden", "Work") is a label stored in `routing.json`.

### Names and addresses

| Item | Value for slot N | Note |
| --- | --- | --- |
| Namespace | `nsvpnN` (`/run/netns/nsvpnN`) | Created by `ip netns add` |
| Host side of veth | `veth-nsvpnN` | `veth` prefix: ignored by connman's blacklist |
| Namespace side of veth | `uplink0` | Name is local to the namespace |
| Link subnet | `10.239.N.0/30`, host `.1`, namespace `.2` | Base configurable; checked against existing routes at start |
| IPv6 link (only if IPv6 is on) | `fd00:239:N::/64` | Otherwise IPv6 is disabled inside the namespace |
| Routing table on the host | `2000 + N` (named `nsvpnN` in `rt_tables.d`) | See Host routing |
| Tunnel interface | `wg0` or `tun0` inside the namespace | |

### WireGuard in a namespace

1. Create `wgnsN` in the host namespace and load the keys with `wg setconf`, fed by `wg-quick strip` of the profile.
2. Set the WireGuard socket mark: `wg set wgnsN fwmark 0x5100`. The encrypted UDP then always takes the host's main table, even in "all except" mode (see loop avoidance).
3. Move the interface into the namespace, rename it `wg0`, add the profile's addresses and MTU, bring it up.
4. In the namespace: default route via `wg0`, `ip_forward=1`, MASQUERADE out of `wg0`.

The UDP socket stays in the host namespace, so the tunnel's own packets leave through the normal uplink. Nothing else in the namespace can reach the internet except through `wg0`.

### OpenVPN in a namespace

OpenVPN cannot use the move trick, so the daemon itself runs inside the namespace (systemd `NetworkNamespacePath=`). Its traffic to the server goes through the veth and is NATed by the host.

- nsvpn renders a runtime copy of the profile to `/run/nsvpn/nsvpnN/openvpn.conf`. Server names in `remote` lines are resolved on the host first and replaced by IP addresses, so the namespace never needs DNS before the tunnel is up.
- Pushed routes (`redirect-gateway`) apply inside the namespace only, which is what we want.
- Pushed DNS servers are written to `/etc/netns/nsvpnN/resolv.conf` by an up script.
- The host needs `net.ipv4.ip_forward=1` for this. See Firewall footprint for how forwarding is limited to the veth links.

### Kill switch inside the namespace

The namespace's iptables `filter` table has policy DROP on INPUT, FORWARD and OUTPUT, plus:

- `lo` allowed.
- Anything in or out through `wg0` or `tun0` allowed.
- FORWARD from `uplink0` to the tunnel allowed, and replies back (conntrack ESTABLISHED,RELATED). This is the host traffic that nsvpn routes into the namespace.
- Out through `uplink0` only to the resolved OpenVPN server address, port and protocol. Nothing for WireGuard.

If the tunnel goes down, traffic routed into the namespace hits the DROP policy instead of leaking. The same rules exist for IPv6 with ip6tables when IPv6 is enabled; otherwise IPv6 is switched off in the namespace with `disable_ipv6=1`.

## Host routing

Kodi and other host processes are steered by routing tables alone: a destination listed in a namespace's table is routed through that namespace's veth, and a lookup that finds nothing falls through to `main`. No packet marking is needed for selection, so this core is identical in variant B.

```mermaid
flowchart LR
    apps["Kodi, host apps"] --> rules{"Routing rules"}
    rules -- "listed: table nsvpnN<br/>via veth" --> uplink
    rules -- "no match: main<br/>direct" --> eth0["eth0: LAN and internet"]
    subgraph ns["Namespace nsvpnN"]
        uplink["uplink0, kill switch"] --> tunnel["wg0 or tun0 to VPN"]
    end
    tunnel -- "encrypted UDP" --> eth0
```

WireGuard's encrypted packets leave from the host side, which is why rule 18000 sends them straight to `main`. If the tunnel drops, unreachable routes and the namespace's DROP policy stop the traffic.

### Rules, in priority order

| Priority | Rule | Purpose |
| --- | --- | --- |
| 18000 | `fwmark 0x5100 lookup main` | WireGuard's own encrypted UDP always goes direct |
| 18100 | `iif veth-nsvpnN lookup main` (one per OpenVPN namespace) | OpenVPN's upstream traffic, forwarded by the host, goes direct |
| 18200 | `to 10.239.0.0/16 lookup main` | Traffic to the veth links themselves never enters a VPN table |
| 20000 + N | `lookup nsvpnN` (each "only listed" namespace) | Listed destinations go through namespace N |
| 29000 | `lookup nsvpnN` (the one "all except" namespace) | Everything else goes through that namespace |
| 32766 | `lookup main` | Normal routing |

"Only listed" namespaces come first, so their destinations win over an "all except" default. At most one namespace can be in "all except" mode.

### What goes into a table

**"Only listed":** for every destination, two routes:

- `<dest> via 10.239.N.2 dev veth-nsvpnN metric 100`: the working path.
- `unreachable <dest> metric 4000`: the kill switch.

When the namespace stops, the veth disappears and the kernel drops the working route; the `unreachable` route remains, so those destinations fail instead of leaking. A per-namespace option "Block when the VPN is down" (default on) controls whether the `unreachable` routes are installed.

**"All except":**

- `default via 10.239.N.2 dev veth-nsvpnN metric 100` plus `unreachable default metric 4000`.
- `throw` routes for every exception. `throw` ends the lookup in this table and moves on to `main`.

The exception list always contains:

- every subnet connected in `main` (the LAN, picked up automatically and kept current), except our own veth links;
- link-local `169.254.0.0/16`, multicast `224.0.0.0/4`, broadcast `255.255.255.255`;
- the user's own exceptions: IPs, CIDRs, and domains resolved by the forwarder.

So local files on a NAS, UPnP/DLNA and the neighbours' IPs stay off the tunnel without any setup.

### Details that matter

- **Source address:** host traffic routed into a namespace leaves with source `10.239.N.1`. The namespace MASQUERADEs it on the tunnel, and replies return the same way.
- **Route ownership:** nsvpn tags its routes with its own `proto` value, so it can list, replace or flush exactly its own routes. All changes go in atomically through `ip -batch`.
- **Changing rules:** new rules apply to new connections. An open connection whose path changes may drop and reconnect; the UI says so when rules are applied during playback.
- **IPv6:** the same rules and tables exist under `ip -6` when IPv6 is enabled on the host. Otherwise nsvpn installs nothing for IPv6.
- **Apps bound to a namespace** (see App binding) run inside it and never use these tables.

## DNS design

A small forwarder, `nsvpn-dns`, sits in front of connman's dnsproxy. It sends each query to the right resolver for its policy and adds routes for domain rules from the answers. connman, its cache and its config stay untouched.

### The forwarder

- Python 3.9 standard library only (asyncio, UDP and TCP), shipped in the package.
- Listens on `127.0.0.53:53` and `[::1]:5300` (connman holds `[::1]:53`).
- Runs as system user `nsvpn-dns` with only `CAP_NET_ADMIN` (to change routes) and `CAP_NET_BIND_SERVICE`, through systemd `AmbientCapabilities=`.
- `Restart=always`. While it is stopped, the DNS redirect below is removed, so a crash never leaves the device without DNS.

### Redirect without touching connman

connman 1.41 rewrites `/etc/resolv.conf` and has no `ResolvConf=` setting, so nsvpn leaves the file alone and redirects instead:

```
iptables  -t nat -A NSVPN-DNS -d 127.0.0.1 -p udp --dport 53 -m owner ! --uid-owner nsvpn-dns -j DNAT --to-destination 127.0.0.53:53
iptables  -t nat -A NSVPN-DNS -d 127.0.0.1 -p tcp --dport 53 -m owner ! --uid-owner nsvpn-dns -j DNAT --to-destination 127.0.0.53:53
ip6tables -t nat -A NSVPN-DNS -d ::1 -p udp --dport 53 -m owner ! --uid-owner nsvpn-dns -j DNAT --to-destination [::1]:5300
ip6tables -t nat -A NSVPN-DNS -d ::1 -p tcp --dport 53 -m owner ! --uid-owner nsvpn-dns -j DNAT --to-destination [::1]:5300
```

The owner match exempts the forwarder's own queries to connman, so there is no loop. With connman 2.0 this can later become `ResolvConf=` in connman's config instead.

### Which resolver answers

| Query | "Only listed" namespace | "All except" namespace |
| --- | --- | --- |
| Name matching a VPN domain rule | Profile's VPN DNS server, through the tunnel | Profile's VPN DNS server, through the tunnel |
| Name matching an exception domain | n/a | connman (direct) |
| Local names: single label, `.local`, `.lan`, LAN reverse zones | connman (direct) | connman (direct) |
| Everything else | connman (direct) | Profile's VPN DNS server, through the tunnel |

Asking the VPN's resolver for VPN-bound names matters twice: the ISP does not see those lookups, and geo-dependent CDNs answer with servers that match the VPN exit. The VPN DNS server's own address gets a host route into the namespace table, so the query itself goes through the tunnel. If that resolver cannot be reached and "Block when the VPN is down" is on, the forwarder answers SERVFAIL instead of falling back to connman.

### Domain rules become routes

- A rule `example.com` matches `example.com` and every subdomain.
- For each matching answer, the forwarder follows the CNAME chain and adds every A and AAAA address to the namespace's table: as `via` plus `unreachable` routes for "only listed", or as a `throw` route for an exception.
- The route is added before the answer is returned, so the first connection already takes the right path.
- Lifetime: the record's TTL, but at least 10 minutes, renewed on every new answer. Kodi and libcurl cache answers for a while, so short TTLs must not drop routes still in use.
- Limit: 4,096 dynamic routes per namespace; the oldest expire first.
- Known limit: when two domains with different policies share one CDN address, the namespace with the higher-priority rule wins for that address.

### DNS inside namespaces

Apps bound to a namespace use `/etc/netns/nsvpnN/resolv.conf`, which lists the profile's VPN DNS servers. They never see the forwarder or connman.

## App binding

A systemd service is bound to a namespace by a drop-in that runs it inside that namespace, with the namespace's DNS. The app then has no network path except the tunnel.

### How a binding is applied

A systemd generator, `/usr/lib/systemd/system-generators/nsvpn-generator`, reads `routing.json` early at boot and writes one drop-in per bound unit:

```
[Unit]
BindsTo=nsvpn@N.service
After=nsvpn@N.service

[Service]
NetworkNamespacePath=/run/netns/nsvpnN
BindReadOnlyPaths=/etc/netns/nsvpnN/resolv.conf:/etc/resolv.conf
```

A generator runs before any unit starts, so a bound service never starts outside its namespace at boot. When the user changes a binding, the helper reruns the generator, calls `systemctl daemon-reload` and restarts that unit.

`BindsTo=` ties the app to the namespace unit, not to the tunnel. If the tunnel drops, the namespace stays and its DROP policy cuts the app off; the app keeps running and recovers when the tunnel is back.

### Reaching a bound app from the LAN

A bound app cannot be reached from the LAN by default, for example Transmission's web UI. A binding can list ports to expose, such as `9091/tcp`:

- host `nat PREROUTING`: DNAT from the LAN to `10.239.N.2:9091`;
- host `nat POSTROUTING`: MASQUERADE out of `veth-nsvpnN` for that port, so replies return over the veth and not the tunnel;
- namespace `filter INPUT`: accept that port from `uplink0`.

### What cannot be bound

- `mediacenter.service` (Kodi): one process, so it uses host routing instead.
- `connman.service`, `ssh.service`, `nsvpn@.service`, `nsvpn-dns.service`, and every unit that is not a service.

The UI only offers enabled services outside this list.

### One-off commands

`nsvpn-exec <label or N> -- <command>` runs a single command inside a namespace as the calling user. It is meant for testing and scripts, for example `nsvpn-exec Sweden -- curl ifconfig.me`.

## Configuration schema

All bindings live in one file, `/etc/osmc-vpn/routing.json` (mode 0644, no secrets), written only by the helper and always atomically. A profile's mode is stored in the VPN module's own profile metadata as `"mode": "device"` or `"mode": "namespace"`.

```json
{
  "version": 1,
  "link_base": "10.239.0.0/16",
  "namespaces": [
    {
      "slot": 0,
      "label": "Sweden",
      "profile": {"kind": "wireguard", "name": "mullvad-se"},
      "policy": "only_listed",
      "block_when_down": true,
      "autostart": true,
      "rules": [
        {"type": "domain", "value": "svtplay.se"},
        {"type": "cidr", "value": "203.0.113.0/24"},
        {"type": "ip", "value": "198.51.100.7"}
      ],
      "exceptions": [],
      "apps": [
        {"unit": "transmission-daemon.service", "expose": ["9091/tcp"]}
      ]
    },
    {
      "slot": 1,
      "label": "Everything else",
      "profile": {"kind": "openvpn", "name": "work"},
      "policy": "all_except",
      "block_when_down": true,
      "autostart": false,
      "rules": [],
      "exceptions": [
        {"type": "domain", "value": "netflix.com"},
        {"type": "ip", "value": "192.168.1.10"}
      ],
      "apps": []
    }
  ]
}
```

The helper rejects a file that breaks any of these rules:

- `slot` 0 to 15 and unique; `label` unique, 1 to 32 characters.
- `profile` exists in the VPN module, is in namespace mode, and is used by one namespace only.
- At most one namespace with `policy: all_except`.
- `rules` only with `only_listed`, `exceptions` only with `all_except`; `apps` with either.
- Rule types: `ip`, `cidr`, `domain` (IPv6 values allowed). At most 256 static entries per namespace.
- `link_base` must be a /16 that overlaps no existing route.
- An app unit appears in one namespace only and is not on the blocked list in App binding.

## Firewall footprint

Variant A adds a few named legacy-iptables chains and never changes a policy or touches anyone else's rules. Selection is done by routing, so the mangle table is not used at all.

### On the host

| Table | Chain | Jumped to from | Contents |
| --- | --- | --- | --- |
| nat | `NSVPN-DNS` | OUTPUT, position 1 | DNS redirect to the forwarder (IPv4 and IPv6), only while `nsvpn-dns` runs |
| nat | `NSVPN-PRE` | PREROUTING, position 1 | DNAT for exposed app ports |
| nat | `NSVPN-POST` | POSTROUTING, position 1 | MASQUERADE of OpenVPN namespaces' upstream traffic; MASQUERADE into the veth for exposed ports |
| filter | `NSVPN-FWD` | FORWARD, position 1 | Accept veth upstream traffic and its replies, and exposed ports |

Forwarding: OpenVPN namespaces need `net.ipv4.ip_forward=1`. If it was 0 before nsvpn set it, `NSVPN-FWD` ends by dropping new forwarded connections that are not ours, so the device does not turn into a router for the LAN. nsvpn restores the old value when the last OpenVPN namespace stops.

### Inside each namespace

| Table | Contents |
| --- | --- |
| filter | Policy DROP on INPUT, FORWARD, OUTPUT, plus the kill-switch rules from Namespace model and the exposed ports |
| nat | MASQUERADE out of `wg0` or `tun0` |

IPv6 mirrors this with ip6tables when IPv6 is enabled; otherwise IPv6 is disabled inside the namespace.

### Lifecycle

- Chains are created and the jumps inserted when the first namespace starts; both are removed when the last one stops.
- Every apply is a single `iptables-restore --noflush` per table, so rules change atomically.
- At package removal, `prerm` stops everything and removes every `NSVPN-*` chain; nothing else is touched.

Variant B puts the same rules into its own nft tables (`inet nsvpn`, and `ip nsvpn` where needed) with the same names and lifecycle.

## Coexistence

nsvpn detects the other parties that touch routing, DNS or the firewall and either stays out of their way or refuses to start with a clear message.

| Party | What it does | How nsvpn handles it |
| --- | --- | --- |
| Whole-device VPN profile (`wg-quick@osmcwg*`, `openvpn-client@osmcvpn-*`) | Owns the default route, rewrites `resolv.conf` via `dns.sh` | Mutually exclusive in variant A: the helper refuses to start one while the other is active, and the UI explains why |
| connman 1.41 | Rewrites `/etc/resolv.conf`, runs dnsproxy, manages interfaces | `resolv.conf` left alone (DNAT instead); our interfaces use the blacklisted `veth` prefix; WireGuard interfaces live inside namespaces |
| connman tethering | Enables forwarding, adds its own NAT chains | Our chains sit at position 1 and only match our subnets; the forwarding drop rule is skipped while tethering is active |
| Docker (rare on OSMC) | `172.17.0.0/16`, FORWARD policy DROP, `iptable_nat` | `link_base` checked against existing routes; `NSVPN-FWD` accepts our traffic before Docker's rules |
| `nftables.service` | Runs `flush ruleset` on start and stop | Not used in variant A; nsvpn never depends on it |
| My OSMC | Hardcoded module list | Current `myosmc_hook.py` until the module-discovery PR lands |

The whole-device rule is deliberately strict for v1. Running both is possible later (namespace tables before the full tunnel's rules), but it needs its own design and tests.

## Packaging

Both variants are built like other OSMC packages, from a `files/` tree with a `DEBIAN/` directory under `package/` in the osmc repo, as `Architecture: all`. They differ only in the firewall backend, the dependencies and the kernel check.

| | Variant A | Variant B |
| --- | --- | --- |
| Package (follows OSMC naming) | `nsvpn-legacy-osmc` | `nsvpn-osmc` |
| Kernel accepted by `preinst` | 4.x | 5.2 and later |
| Depends | `iproute2, iptables, wireguard-tools, python3 (>= 3.9)` | `iproute2, nftables, wireguard-tools, python3 (>= 3.9)` |
| Recommends | `openvpn` | `openvpn` |
| Provides / Conflicts / Replaces | `nsvpn`, and each other | `nsvpn`, and each other |

Switching from A to B is `apt install nsvpn-osmc`: profiles and `routing.json` stay, only the backend changes.

### What the package installs

| Path | Content |
| --- | --- |
| `/usr/lib/nsvpn/` | Helper, namespace up/down scripts, DNS forwarder, backend module |
| `/usr/sbin/nsvpn-exec` | One-off commands in a namespace |
| `/usr/lib/systemd/system/` | `nsvpn@.service`, `nsvpn-dns.service` |
| `/usr/lib/systemd/system-generators/nsvpn-generator` | App-binding drop-ins |
| `/etc/iproute2/rt_tables.d/nsvpn.conf` | Table names `nsvpn0` to `nsvpn15` |
| `/etc/sudoers.d/nsvpn` | `osmc` may run exactly `/usr/lib/nsvpn/osmcvpn-helper` as root |
| `/usr/share/kodi/addons/script.module.osmcsetting.vpn/` | The VPN module, now as a system addon, with the helper removed from it |

Shipping the module in the package fixes the root-helper-in-a-user-writable-path issue: the Kodi side calls the root-owned helper in `/usr/lib/nsvpn/` through the sudoers entry.

### Maintainer scripts

- `preinst`: refuses the wrong kernel with a message that names the right package.
- `postinst`: creates system user `nsvpn-dns`, runs `systemctl daemon-reload`, moves existing VPN profiles to the new helper's layout if needed.
- `prerm`: stops all `nsvpn@` units and `nsvpn-dns`, removes all `NSVPN-*` chains, routes and rules.
- `postrm purge`: removes `routing.json` and `/run/nsvpn`; profiles stay, since they belong to the VPN module.

## Risks, open questions, out of scope

### Risks

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Kodi or libcurl caches a DNS answer past the route's lifetime | A connection to a VPN-bound name goes direct | 10-minute floor on route lifetime; tested in Milestone 10 |
| CDN addresses shared between domains with different policies | One domain takes the other's path | Documented; IP or CIDR rules as a workaround |
| `ip_forward` interacting with connman tethering | Tethering or OpenVPN namespaces break | Forwarding drop rule skipped while tethering is active; dedicated test |
| Routing changes during playback | Open stream drops and reconnects | UI warns before applying |
| 32-bit Python on a busy device | Forwarder adds DNS latency | Measure in Milestone 5; target under 5 ms added per query |

### Open questions

- [ ] Ship the VPN module inside the package as a system addon, or keep it as a Kodi zip that calls the packaged helper?
- [ ] Is `10.239.0.0/16` free on typical OSMC networks, or should the default come from `100.64.0.0/10`?
- [ ] Should exposed app ports be reachable from the LAN only, or also from tethered clients?
- [ ] Package names: `nsvpn-legacy-osmc` and `nsvpn-osmc`, or something closer to the existing module's name?
- [ ] Is it OK that whole-device and namespace tunnels can't run at the same time in v1?

### Out of scope for v1

- Whole-device and namespace tunnels at the same time.
- Binding Kodi addons individually (they share Kodi's process).
- Per-app split inside a bound service.
- connman 2.0 integration (`ResolvConf=`, DoH), which belongs with the connman 2.0 release.
