# Milestone 2b – OpenVPN in a namespace, testing on the Vero

Version 0.2.0 adds OpenVPN profiles. The `openvpn` daemon runs inside the namespace as `nsvpn-openvpn@N.service`; its traffic to the server is forwarded and NATed by the host, and nothing else is forwarded. WireGuard works as before.

## 1. Stop WireGuard and upgrade

```bash
sudo systemctl disable --now nsvpn@0
sudo apt install ./nsvpn-system-osmc_0.2.0_all.deb
```

## 2. Profile

Put the provider's config and any files it refers to (`ca.crt`, `ta.key` …) in `/etc/openvpn/client/`. The name of the config file is the profile name:

```bash
sudo install -m 600 provider.ovpn /etc/openvpn/client/prov.conf     # profile "prov"
```

If it needs a login, put username and password on two lines next to it:

```bash
printf '%s\n%s\n' 'USERNAME' 'PASSWORD' | sudo install -m 600 /dev/stdin /etc/openvpn/client/prov.auth
```

Profiles stored by the My OSMC VPN module (`osmcvpn-<name>.conf`) are found by their name too, with their `.auth` file.

nsvpn takes out what it controls itself (`dev`, `up`/`down` scripts, `script-security`, `user`/`group`, `redirect-gateway`, auth paths) and prints what it removed. TAP profiles and `<connection>` blocks are refused.

## 3. Config

Keep the WireGuard namespace and add the OpenVPN one as slot 1. Only one runs at a time.

```json
{
  "version": 1,
  "link_base": "10.239.0.0/16",
  "namespaces": [
    {"slot": 0, "label": "WG test", "profile": {"kind": "wireguard", "name": "test"}, "policy": "all"},
    {"slot": 1, "label": "OVPN test", "profile": {"kind": "openvpn", "name": "prov"}, "policy": "all"}
  ]
}
```

```bash
sudo nsvpnctl check
sudo nsvpnctl --dry-run up 1          # review: rendered openvpn.conf, both firewalls, routes
sudo systemctl start nsvpn@1
sudo nsvpnctl status
journalctl -u nsvpn-openvpn@1 -n 30
```

## 4. Checks

| # | Command | Expected |
| --- | --- | --- |
| 1 | `sudo nsvpnctl status` | `openvpn active, tun0 up`, namespace DNS from the server |
| 2 | `nsvpn-exec 1 -- curl -s https://api.ipify.org` | `<VPN IP>` |
| 3 | `curl -s https://api.ipify.org` (host) | `<VPN IP>` |
| 4 | `nsvpn-exec 1 -- getent hosts osmc.tv` | Resolves (DNS pushed by the server) |
| 5 | `ping -c2 192.168.1.1`, NAS source in Kodi | Works, direct |
| 6 | `cat /proc/sys/net/ipv4/ip_forward` | `1` while up |
| 7 | `sudo iptables -S NSVPN-FWD; sudo iptables -t nat -S NSVPN-POST` | Only the server address(es) and port, then DROP |
| 8 | `ip rule` | Prefs 18000, 18100 (`iif veth-nsvpn1`), 18200, 29000 |
| 9 | `sudo systemctl start nsvpn@0` while slot 1 is up | Refused: only one namespace at a time |

## 5. Kill switch

| # | Action | Expected |
| --- | --- | --- |
| 1 | `sudo systemctl kill -s SIGKILL nsvpn-openvpn@1`, then at once `curl -m 5 -s https://api.ipify.org` | Fails – never `<home IP>` |
| 2 | Wait 10–20 s, `sudo nsvpnctl status` | systemd restarted OpenVPN; `tun0 up` again |
| 3 | `sudo iptables -I NSVPN-FWD 1 -j DROP` (server unreachable), restart with `sudo systemctl restart nsvpn-openvpn@1`, curl | Fails while blocked |
| 4 | `sudo iptables -D NSVPN-FWD 1` | Reconnects within ~30 s |
| 5 | `nsvpn-exec 1 -- curl -m 5 http://192.168.1.1` | Does not reach your LAN |

## 6. Down and switch back

```bash
sudo systemctl stop nsvpn@1
cat /proc/sys/net/ipv4/ip_forward                 # back to 0 (if it was 0 before)
sudo iptables -S | grep NSVPN                     # nothing
ip rule; ip netns list                            # no nsvpn entries
sudo systemctl start nsvpn@0                      # WireGuard again, still works
```

## Known limits

- Server names are resolved once, when the namespace starts. If the provider changes the address, restart the namespace.
- Host DNS still goes direct until the forwarder in Milestone 3.
- IPv6 pushed by the server is ignored.

## What to send back

`sudo nsvpnctl status`, the last 30 lines of `journalctl -u nsvpn-openvpn@1`, and the result of each numbered check, especially anything in the kill-switch table that did not match.
