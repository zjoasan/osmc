# Milestone 2 – testing on the Vero

Milestone 2 brings up a WireGuard tunnel in a namespace and steers host traffic into it with the "only listed", "all except" and "all" policies. Not in this milestone: OpenVPN, the DNS forwarder (domain rules), IPv6, the Kodi UI.

Run everything as `osmc` with `sudo` where shown. `<home IP>` below is your normal public IP; `<VPN IP>` is the WireGuard server's exit address.

## 1. Install

```bash
# on the build machine (or the Vero itself)
bash build-deb.sh
scp dist/nsvpn-system-osmc_0.1.0_all.deb osmc@<vero>:

# on the Vero
sudo apt install ./nsvpn-system-osmc_0.1.0_all.deb
```

apt pulls in `wireguard-tools` and the other dependencies.

## 2. Profile and config

Put the WireGuard config from the remote server on the Vero, readable by root only:

```bash
sudo install -m 600 mywg.conf /etc/wireguard/test.conf
```

It needs `Address`, `DNS`, `[Peer]` with `Endpoint`, and `AllowedIPs = 0.0.0.0/0` (or nsvpn warns that traffic outside AllowedIPs is dropped). Profiles made with the My OSMC VPN module are found by their name as well.

Start with policy `all`:

```bash
sudo tee /etc/osmc-vpn/routing.json >/dev/null <<'EOF'
{
  "version": 1,
  "link_base": "10.239.0.0/16",
  "namespaces": [
    {"slot": 0, "label": "Test", "profile": {"kind": "wireguard", "name": "test"},
     "policy": "all", "block_when_down": true}
  ]
}
EOF
sudo nsvpnctl check
```

## 3. Bring it up

```bash
curl -s https://api.ipify.org; echo          # note <home IP>
sudo nsvpnctl --dry-run up 0                  # review what will run
sudo systemctl start nsvpn@0
sudo nsvpnctl status                          # expect a recent handshake
```

## 4. Checks with policy `all`

| # | Command | Expected |
| --- | --- | --- |
| 1 | `nsvpn-exec 0 -- curl -s https://api.ipify.org` | `<VPN IP>` |
| 2 | `curl -s https://api.ipify.org` (host) | `<VPN IP>` |
| 3 | `ping -c2 192.168.1.1`, and a NAS/SMB source in Kodi | Works, direct |
| 4 | `ip route show table 2000` | `default via 10.239.0.2`, `unreachable default`, `throw` for the LAN |
| 5 | `ip rule` | Prefs 18000, 18200, 29000 |
| 6 | Play a stream in Kodi | Plays |

## 5. Kill switch

| # | Action | Expected |
| --- | --- | --- |
| 1 | `sudo ip netns exec nsvpn0 ip link set wg0 down`, then `curl -m 10 -s https://api.ipify.org` | Times out or fails – never `<home IP>` |
| 2 | LAN ping during 1 | Still works |
| 3 | `sudo ip netns exec nsvpn0 ip link set wg0 up` | Internet back through the VPN (route: `sudo ip netns exec nsvpn0 ip route add default dev wg0`) |
| 4 | `sudo ip netns del nsvpn0` (simulated crash), then curl | Fails: `unreachable default` stays in table 2000 |
| 5 | `sudo nsvpnctl down 0; sudo systemctl reset-failed nsvpn@0` | Everything removed; curl gives `<home IP>` |
| 6 | Inside the namespace: `nsvpn-exec 0 -- ping -c2 192.168.1.1` | Does not reach your LAN: apps in the namespace only have the tunnel |

## 6. Policy `only_listed`

Look up the IPs of a test site and list them:

```bash
getent ahostsv4 api.ipify.org | awk '{print $1}' | sort -u
```

Change the namespace to `"policy": "only_listed"` with those addresses as `{"type": "ip", "value": "..."}` entries in `"rules"`, then:

```bash
sudo systemctl restart nsvpn@0
curl -s https://api.ipify.org; echo           # <VPN IP>: listed
curl -s https://ifconfig.me; echo             # <home IP>: not listed
```

The site may answer from other addresses later; that is what domain rules in Milestone 3 solve.

## 7. Policy `all_except`

Set `"policy": "all_except"` and add an exception, for example the IPs of `ifconfig.me` from `getent ahostsv4 ifconfig.me`. Restart; `api.ipify.org` shows `<VPN IP>`, `ifconfig.me` shows `<home IP>`.

## 8. Boot

```bash
sudo systemctl enable nsvpn@0
sudo reboot
# after boot
sudo nsvpnctl status; curl -s https://api.ipify.org
```

## 9. Removal

```bash
sudo apt remove nsvpn-system-osmc
ip rule; ip netns list                        # no nsvpn rules or namespaces left
```

## Known limits in this milestone

- Host DNS still goes to connman and on to your router, i.e. outside the tunnel, even with `all`. The forwarder in Milestone 3 fixes this.
- Domain rules and IPv6 entries are accepted but not applied; `nsvpnctl` lists what it skipped.
- LAN exceptions are read when the namespace starts. After a network change run `sudo systemctl reload nsvpn@0`.

## What to send back

The output of `sudo nsvpnctl status`, `ip rule`, `ip route show table 2000`, and the result of each numbered check, especially anything in the kill-switch table that did not match.
