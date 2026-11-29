# VPN – a My OSMC module (OpenVPN + WireGuard)

There are two addons:

- **script.module.osmcsetting.vpn** is the My OSMC module. Its OpenVPN and WireGuard tabs create, edit, delete, check and connect profiles. Its Routing tab decides what goes through a VPN.
- **script.osmc.vpntoggle** is "VPN on/off" in **Programs**. One click connects the last used profile, or disconnects if a VPN is up.

## Install

1. Install the system package over SSH. It carries the module's root helper and the namespace routing, and pulls in `wireguard-tools`, `iptables` and (recommended) `openvpn`:
   ```
   sudo apt install ./nsvpn-system-osmc_<version>_all.deb
   ```
2. In Kodi, use **Add-ons → Install from zip file** for both zips, the module first.
3. Add the icon to My OSMC and restart Kodi:
   ```
   sudo bash ~/.kodi/addons/script.module.osmcsetting.vpn/tools/install.sh
   sudo systemctl restart mediacenter
   ```
   The script patches My OSMC's module list, which is hardcoded, and installs an apt hook that re-applies the patch after OSMC updates. It also reports which prerequisites are missing. Undo with `install.sh --remove`.

## Using it

- **Selecting a profile.** OK selects it, which enables **Edit**, **Delete** and **Connect/Disconnect**; they are greyed out until then. Menu/C gives the same actions.
- **Delete.** Asks twice. The second question focuses **Keep** by default.
- **OpenVPN profiles.** Pick the provider's `.ovpn` from this device or from any Kodi file source (SMB, NFS…). Certificates and keys referenced next to it are inlined automatically. Add a username and password if the config needs a login.
- **WireGuard profiles.** Use **Import .conf file**, or type the fields. "Generate a new key pair" creates keys and shows the public key to register with your provider. Typing long keys is easiest from the Kore/Yatse keyboard.
- **Check** tests without changing your routing. For OpenVPN it does a real login with routes and interface setup disabled. For WireGuard it does a handshake on a throw-away interface with no addresses or routes.
- **Store** writes the profile, and asks first if the settings haven't passed a check.
- **One VPN at a time.** Connecting a profile disconnects any other, including a running VPN namespace. **Connect at boot** can be on for one profile only.

## Routing tab (VPN namespaces)

A VPN namespace runs one of your profiles in its own network namespace and decides which traffic uses it:

| Routing mode | Through the VPN | Direct |
|---|---|---|
| Only listed destinations | The listed IPs, networks and domains | Everything else |
| Everything except exceptions | Everything else | Your home network and the exceptions |
| Everything | Everything | Your home network |
| Off | Nothing (the namespace is kept, not started) | Everything |

Your home network, link-local and multicast addresses never go through the VPN, so local files and other devices keep working. **Block when the VPN is down** (on by default) makes VPN-bound traffic fail rather than go direct while the tunnel is down. **Add the server of what is playing** adds the current stream's server as a domain plus its current addresses. Domain names are stored now and take effect with the DNS routing update. **Connect** starts a namespace and stops any other VPN; one runs at a time, and **Start at boot** can be on for one namespace.

## What it writes

| Profile | Files | systemd unit |
|---|---|---|
| OpenVPN | `/etc/openvpn/client/osmcvpn-<name>.conf` (+ `.auth`, `.pass`, all 0600) | `openvpn-client@osmcvpn-<name>` |
| WireGuard | `/etc/wireguard/osmcwg<N>.conf` (0600) | `wg-quick@osmcwg<N>` |
| VPN namespace | `/etc/osmc-vpn/routing.json` | `nsvpn@<N>` |

The module runs its root helper, `/usr/lib/nsvpn/osmcvpn-helper` from the system package, with `sudo -n`; `/etc/sudoers.d/nsvpn` allows exactly that.

`/etc/osmc-vpn/` also holds:
- `dns.sh` sets and restores the VPN's DNS servers.
- `profiles.json` lists profile names and units, with no secrets. The status service reads it without sudo.
- `last.json` records the last used profile.

**Provider-config safety.** Directives in a provider `.ovpn` that run programs or write files (`up`, `down`, `plugin`, `script-security`, `log`, `status`…) are removed, and Check/Store tell you which ones. Windows-only lines such as `block-outside-dns` are dropped silently.

**WireGuard and IPv6.** If IPv6 is disabled on the device, IPv6 addresses and routes are left out of WireGuard profiles, with a warning.

## DNS on OSMC

OSMC's connman runs a DNS proxy on 127.0.0.1 by default. Without changes, lookups would bypass the VPN. When "Use the VPN's DNS servers" is on (OpenVPN) or DNS servers are set (WireGuard), `dns.sh` writes them to `/etc/resolv.conf` while the tunnel is up and restores the previous content afterwards.

wg-quick's own `DNS=` isn't used, because it needs `resolvconf`, which OSMC doesn't ship.

**Caveat:** if connman rewrites `resolv.conf` while connected, for example on a Wi-Fi reconnect, DNS falls back to the local proxy until the VPN reconnects.

## For skins

The toggle's service sets `Window(Home).Property(OSMCVPN.Connected)` (`true` or empty) and `Window(Home).Property(OSMCVPN.Profile)`. It also shows a notification if the VPN drops unexpectedly; this can be switched off in the toggle's settings.

## Tests

The tests live in the nsvpn project (`tests/test_vpn_module.py`, `tests/test_helper_routing.py`) and need neither root nor Kodi. They cover:
- validation, key, endpoint and address parsing;
- `.ovpn` sanitising and inlining;
- WireGuard rendering, including without IPv6;
- exclusive autostart;
- store/edit/delete/status in a sandbox;
- the Routing actions: create, edit, delete, start/stop, one at a time, autostart.
