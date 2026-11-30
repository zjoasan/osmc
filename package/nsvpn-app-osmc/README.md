# nsvpn-app-osmc – VPN for OSMC (Vero V)

One package, installed from **My OSMC > App Store** (or `sudo apt install nsvpn-app-osmc`), gives:

| Part | Where | What |
|---|---|---|
| `script.module.osmcsetting.vpn` | **My OSMC > VPN** | OpenVPN, WireGuard and Routing folders: create, check, connect, edit and delete profiles and VPN namespaces |
| `script.osmc.vpntoggle` | **Programs > VPN on/off** | One click: disconnects if a VPN is up, else connects the profile or namespace used last |
| `osmcvpn-helper`, `nsvpnctl` | `/usr/lib/nsvpn` | The root helper (run by osmc-actiond, action group `vpn`) and the namespace routing |
| `nsvpn-monitor` | `nsvpn-monitor.service` | Reports VPN changes in Kodi through `osmc-notify` |

It depends on `openvpn` and `wireguard-tools`. WireGuard's kernel support comes with the OSMC kernel; the
Debian `wireguard` metapackage is deliberately not used, because it would pull in DKMS.

The add-ons ship unpacked in `/usr/share/kodi/addons` and are registered and enabled with
`osmc-addon-ctl`. My OSMC finds the module as an *extra module* (any enabled
`script.module.osmcsetting.*` add-on with a `<package>/osmc/osmc_setting.py`, see
`service.osmc.settings/resources/lib/osmcsettings/extra_modules.py`) and lists **VPN** after its own
modules. The postinst sends `refresh_modules` to My OSMC, so the icon appears without restarting Kodi.

## On the app.osmc core

| Core part | Used for |
|---|---|
| `osmc-actiond` | runs the root helper (group `vpn`): timeouts, captured output, JSON replies, and jobs for the slow actions (connect, start, stop or delete a VPN namespace) that keep running while Kodi goes on |
| `osmccommon` (mediacenter-addon-osmc) | the folder, the folder watcher, the profile editor's loop and the dialogs; `osmcvpn` keeps only what is the VPN's own |
| `osmc-addon-ctl` | registers, enables, updates and removes the two add-ons from the package scripts |
| `osmc-notify` | nsvpn-monitor's notifications, and osmc-actiond's when a background job ends |

## Using it

**My OSMC > VPN** is a folder drawn by the skin, like Network and App Store:

- **OpenVPN** and **WireGuard** list the profiles with their state. Selecting one offers
  Connect/Disconnect, Edit and Delete; the context menu has the same. **New OpenVPN profile…** /
  **New WireGuard profile…** open the editor.
- **Routing** lists the VPN namespaces the same way.
- The editor is a list of settings, each with a hint, then **Check** and **Store**:
  - *OpenVPN:* pick the provider's `.ovpn` from this device or any Kodi file source (SMB, NFS…);
    certificates and keys next to it are inlined. Add a username and password if it needs a login.
  - *WireGuard:* import a `.conf`, or type the fields. *Generate a new key pair* shows the public key
    to register with the provider.
  - **Check** tests without changing your routing (OpenVPN: a real login without routes; WireGuard: a
    handshake on a throw-away interface). **Store** asks first if the settings have not passed a check.
- **Delete** asks twice; the second question focuses **Keep**.
- **One VPN at a time.** Connecting a profile or a namespace stops any other. **Connect at boot** /
  **Start at boot** can be on for one only.

The folder refreshes itself while it shows when a VPN starts, stops or loses contact elsewhere.

### Routing (VPN namespaces)

A VPN namespace runs one of your profiles in its own network namespace and decides which traffic uses it:

| Routing mode | Through the VPN | Direct |
|---|---|---|
| Only listed destinations | The listed IPs, networks and domains | Everything else |
| Everything except exceptions | Everything else | Your home network and the exceptions |
| Everything | Everything | Your home network |
| Off | Nothing (the namespace is kept, not started) | Everything |

Your home network, link-local and multicast addresses never go through the VPN. **Block when the VPN is
down** (on by default) makes VPN-bound traffic fail rather than go direct while the tunnel is down.
**Add the server of what is playing** adds the current stream's server as a domain plus its current
addresses. Domain names are stored now and take effect with the DNS routing update.

### VPN on/off

One click in **Programs** turns the VPN off if a profile or a namespace is up, otherwise connects the one
used last. With nothing used yet, or with **Ask which VPN to connect** on in its settings, it offers the
profiles and namespaces to choose from.

## Notifications

`nsvpn-monitor` (root) checks every 10 seconds, with the same view as My OSMC, and queues a notification
with `osmc-notify`, which My OSMC shows in Kodi:

| When | Message |
|---|---|
| A VPN comes up, also at boot | Connected: *name* |
| It is stopped outside My OSMC (SSH, `systemctl`) | Disconnected: *name* |
| A connected VPN has had no contact for a minute | Connection lost: *name*. Reconnecting… |
| A VPN tries for a minute without contact | No contact with the VPN server: *name* |
| A VPN fails | Connection lost / Could not connect: *name* |
| It is back after one of these | Connection restored: *name* |

For a VPN namespace without contact the message says whether its traffic is **blocked** (Block when the
VPN is down) or **goes direct** meanwhile. Changes made from My OSMC or VPN on/off are reported by them,
so the monitor stays quiet about those. One left running in the background (Cancel in the progress
dialog) is reported by osmc-actiond when it ends, through `osmc-notify` as well. Notifications Kodi has not shown within 10 minutes are dropped.

Choose what is shown in `/etc/default/nsvpn-monitor`: `NOTIFY=all` (default), `problems` or `none`, then
`sudo systemctl restart nsvpn-monitor`.

## For skins

`script.osmc.vpntoggle`'s service sets, from `/run/osmc-vpn/status.json` (kept by `nsvpn-monitor`):

- `Window(Home).Property(OSMCVPN.Connected)`: `true` while a VPN is connected, else empty
- `Window(Home).Property(OSMCVPN.State)`: `connected`, `connecting`, `waiting` or empty
- `Window(Home).Property(OSMCVPN.Profile)`: the profile or namespace that is up
- `Window(Home).Property(OSMCVPN.Type)`: `openvpn`, `wireguard` or `namespace`

## What it writes

| Profile | Files | systemd unit |
|---|---|---|
| OpenVPN | `/etc/openvpn/client/osmcvpn-<n>.conf` (+ `.auth`, `.pass`, all 0600) | `openvpn-client@osmcvpn-<n>` |
| WireGuard | `/etc/wireguard/osmcwg<N>.conf` (0600) | `wg-quick@osmcwg<N>` |
| VPN namespace | `/etc/osmc-vpn/routing.json` | `nsvpn@<N>` |

`/etc/osmc-vpn/` also holds `dns.sh` (sets and restores the VPN's DNS servers), `profiles.json` (names
and units, no secrets, world-readable) and `last.json` (the profile or namespace used last).
`/usr/lib/osmc-actiond/groups.d/vpn.json` lets osmc-actiond run `/usr/lib/nsvpn/osmcvpn-helper` for root and
the osmc group, with exactly the helper's actions. There is no sudoers file any more: 1.3.0 removes 1.2.0's
`/etc/sudoers.d/nsvpn` on upgrade (kept as `nsvpn.dpkg-bak`, which sudo ignores, if it had been edited).

Removing the package stops the VPN namespaces and the monitor and removes the add-ons. Profiles stay in
place, also on purge.

**Provider-config safety.** Directives in a provider `.ovpn` that run programs or write files (`up`,
`down`, `plugin`, `script-security`, `log`, `status`…) are removed, and Check/Store tell you which ones.
Windows-only lines such as `block-outside-dns` are dropped silently.

**WireGuard and IPv6.** If IPv6 is disabled on the device, IPv6 addresses and routes are left out of
WireGuard profiles, with a warning.

## DNS on OSMC

OSMC's connman runs a DNS proxy on 127.0.0.1 by default. Without changes, lookups would bypass the VPN.
When *Use the VPN's DNS servers* is on (OpenVPN) or DNS servers are set (WireGuard), `dns.sh` writes them
to `/etc/resolv.conf` while the tunnel is up and restores the previous content afterwards. wg-quick's own
`DNS=` isn't used, because it needs `resolvconf`, which OSMC doesn't ship.

**Caveat:** if connman rewrites `resolv.conf` while connected, for example on a Wi-Fi reconnect, DNS falls
back to the local proxy until the VPN reconnects.

## Upgrading from nsvpn-system-osmc and the zip add-ons

`nsvpn-app-osmc` replaces `nsvpn-system-osmc`. Its postinst removes the old My OSMC apt hook
(`/etc/apt/apt.conf.d/99-osmc-vpn`, `/usr/local/sbin/osmc-vpn-myosmc-hook`) and moves zip-installed
copies of the two add-ons out of `~/.kodi/addons` (to `~/.kodi/temp`), since Kodi would prefer them over
the packaged ones. Profiles and namespaces are kept.

## Building

`make` in `package/nsvpn-app-osmc` (as root, like the other OSMC packages) checks that the versions in
`files/DEBIAN/control`, both `addon.xml` files and `app.json` agree, syntax-checks the Python, shell, XML
files and the osmc-actiond group file, runs `tests/test_vpn_myosmc.py`, and builds `nsvpn-app-osmc.deb` plus
`vero5-nsvpn-app-osmc.json` for the App Store.

## Tests

`tests/test_vpn_myosmc.py` (in this package, run by the build and by `make test`) runs the My OSMC module
and VPN on/off on a fake Kodi against the real osmc-actiond and a stand-in helper, and checks that the
`vpn` group allows exactly the helper's actions. It needs the sibling packages `osmc-actiond` and
`mediacenter-addon-osmc` in the tree, and neither root nor Kodi.

The helper's own tests live in the nsvpn project (`tests/test_helper_routing.py`, and
`tests/test_vpn_module.py` for the module as it was with `sudo`).
