# Kodi Routing tab – testing on the Vero

nsvpn-system-osmc 0.3.0 carries the VPN module's root helper (`/usr/lib/nsvpn/osmcvpn-helper`, allowed by `/etc/sudoers.d/nsvpn`) and its new routing actions. Module 1.1.0 no longer bundles the helper and adds the **Routing** tab.

## 1. Install

```bash
sudo systemctl stop 'nsvpn@*'
sudo apt install ./nsvpn-system-osmc_0.3.0_all.deb
sudo -l -U osmc | grep osmcvpn-helper          # the sudoers rule is in place
```

In Kodi: **Add-ons → Install from zip file → script.module.osmcsetting.vpn-1.1.0.zip**. It replaces 1.0.0. The My OSMC icon stays (the apt hook from `tools/install.sh` keeps it).

## 2. Profiles first

The Routing tab only offers profiles made in the OpenVPN and WireGuard tabs. The hand-made test files from Milestone 2 (`/etc/wireguard/test.conf`, `/etc/openvpn/client/prov.conf`) are not module profiles: import the same `.conf` and `.ovpn` in those tabs, then remove the old namespaces or start fresh:

```bash
sudo rm /etc/osmc-vpn/routing.json               # optional: start with an empty Routing tab
```

Profiles made by the module set DNS through `dns.sh`; nsvpnctl 0.3.0 reads those servers for the namespace too.

## 3. Checks in Kodi

| # | Action | Expected |
| --- | --- | --- |
| 1 | My OSMC → VPN → **Routing** | Third tab; "No VPN namespaces yet" text |
| 2 | **New** → VPN profile (WireGuard) → Routing mode **Everything** → Save | Listed as Disconnected; summary shows profile and mode |
| 3 | Select it → **Connect** | Busy spinner, "Started …", state Connected |
| 4 | Over SSH: `curl -s https://api.ipify.org`; `sudo nsvpnctl status` | `<VPN IP>`; slot shown with handshake |
| 5 | Play something from the NAS / local network | Plays (home network stays direct) |
| 6 | WireGuard tab → connect a profile | The namespace stops (one VPN at a time); Routing tab shows Disconnected |
| 7 | Routing → **Edit** → mode **Only listed destinations** → Destinations → **+ Add IP address or network** `203.0.113.10` → Save while connected | Saved; routes reload without a restart (`ip route show table 200N`) |
| 8 | Start a web stream, open My OSMC → VPN → Routing → Edit → Destinations → **+ Add the server of what is playing** | Domain plus its current addresses listed; after Save, `curl` to that host goes through the VPN |
| 9 | **+ Add domain name** | Stored, with the note that domains take effect with the DNS update |
| 10 | Edit → change the VPN profile to the OpenVPN one → Save while connected | Namespace restarts with OpenVPN |
| 11 | Edit → **Start at boot** Yes → Save; `systemctl is-enabled nsvpn@N` | `enabled`; turning it on for another namespace disables the first |
| 12 | OpenVPN tab → **Delete** the profile a namespace uses | Refused: "used by the VPN namespace …" |
| 13 | Routing → **Delete** | Asks once (focus on Cancel); namespace stopped and removed, profile kept |
| 14 | Mode **Off** on a running namespace → Save | Namespace stops; Connect is refused until a mode is chosen |
| 15 | Profile details in the OpenVPN/WireGuard tab | "Used by namespace: …" for profiles a namespace uses |

## 4. Edge checks

- Back out of the editor after changing something: asks "Discard your changes?" with focus on **Keep editing**.
- Two namespaces with the same name: refused.
- A namespace whose tunnel cannot connect (wrong key): Connect reports "not connected yet", state Connecting, and `curl` fails rather than going direct.

## What to send back

Anything that didn't match, with the last lines of the Kodi log (`grep script.module.osmcsetting.vpn ~/.kodi/temp/kodi.log | tail -30`) and `sudo journalctl -u 'nsvpn@*' -n 30`. Screenshots of the Routing tab and the editor help with layout issues.
