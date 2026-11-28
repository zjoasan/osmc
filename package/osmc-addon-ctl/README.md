# osmc-addon-ctl

Manage Kodi add-ons from the shell and from Debian maintainer scripts, without
JSON-RPC over TCP.

## How it works

`osmc-addon-ctl` picks a path for every request:

| Situation | What happens |
|---|---|
| Kodi running, `service.osmc.addonctl` up | Request goes over `/run/osmc-addon-ctl/ctl.sock` to the service add-on, which acts inside Kodi with `xbmc.executeJSONRPC` and the `UpdateLocalAddons` builtin. No network setting needed, Kodi's cache stays correct, a service add-on is really started or stopped. |
| Kodi stopped | `Addons<N>.db` (highest N) is edited directly, under a lock shared with mediacenter's `ExecStartPre`. |
| Kodi running, service not reachable yet (e.g. Kodi still starting) | Waits `--wait` seconds (default 15), then queues the request in `/var/lib/osmc-addon-ctl/queue`. |
| No database yet (fresh install, Kodi never started) | Queued. |

The queue is drained by the service add-on (at start and every 5 s) and by
`ExecStartPre=-/usr/bin/osmc-addon-ctl apply-queue` in a `mediacenter.service`
drop-in, which also enables `service.osmc.addonctl` itself unless the user
disabled it on purpose (Kodi's `disabledReason` 1).

Run as root, the tool first drops to the `osmc` user (`--user`), so it never
leaves root-owned files or SQLite journals in `~osmc/.kodi`.

## Commands

```
osmc-addon-ctl install [--system] [--no-enable] [--skip-deps] ZIP...
                                        unpack add-on zip(s), register and enable them
osmc-addon-ctl register [--enable] ID   make Kodi pick up an add-on whose files were just installed
osmc-addon-ctl enable ID | disable ID
osmc-addon-ctl update [--no-restart] ID rescan; restart it if it is a running service
osmc-addon-ctl remove [--purge-files] ID disable and unregister; --purge-files also deletes the files,
                                        never ones a .deb installed
osmc-addon-ctl status ID                exit 0 enabled, 1 disabled / not registered
osmc-addon-ctl list [--enabled|--disabled]
osmc-addon-ctl rescan | ping | find-db | apply-queue
```

Options: `--online` / `--offline` to force a path, `--force` to edit the DB even
though Kodi runs, `--no-queue`, `--wait N`, `--kodi-home`, `-q`.

Exit codes: 0 ok, 1 not enabled / not registered, 2 no database, 3 error, 4 queued.

## Installing from a zip

```
osmc-addon-ctl install plugin.video.foo-1.2.0.zip              # -> ~osmc/.kodi/addons (user)
sudo osmc-addon-ctl install --system service.vpn.handler.zip   # -> /usr/share/kodi/addons (system)
osmc-addon-ctl install script.module.bar.zip plugin.video.foo.zip   # dependencies first, one call
```

The zip must look like the ones Kodi's "Install from zip file" accepts: one top folder
named exactly like the add-on id, containing `addon.xml`. Absolute paths, `..`,
symlinks and archives that unpack to more than 1 GiB are refused. The add-on is
unpacked next to its final place and swapped in, so a running Kodi never sees half a
add-on; an existing copy is replaced, and a running service is restarted on the new code.

Hard `<requires>` are checked against the add-ons on disk and the other zips in the
same call; a missing or too old dependency aborts before anything is written
(`--skip-deps` to override). Dependencies are not fetched from a repository, because
Kodi has no non-interactive way to do that.

**User vs. system.** A system add-on cannot be uninstalled from Kodi's GUI, only disabled,
which suits maintenance add-ons (VPN handler, the FTP server's settings UI). `install`
refuses when the same id already exists in the other location, since two copies make it
unclear which one Kodi loads (`--force` to override), and refuses to overwrite a system
add-on that belongs to a `.deb`.

Zip installs are recorded in `/var/lib/osmc-addon-ctl/installed/<id>.json`.
`remove --purge-files` then disables the add-on, deletes its folder (root for system
add-ons) and has Kodi forget it. A folder that `dpkg` owns is never deleted: remove the
package instead.

## Shipping an add-on in an OSMC package

Prefer shipping the add-on unpacked in the `.deb`, at `/usr/share/kodi/addons/<id>/`,
rather than shipping a zip and running `install` from the postinst: dpkg then tracks the
files, upgrades replace them, and `apt remove` deletes them. This is the right way to give
e.g. `ftp.app.osmc` a settings add-on. Add `Depends: osmc-addon-ctl`.

`postinst`:
```sh
case "$1" in
configure)
    if [ -z "$2" ]; then
        osmc-addon-ctl register --enable service.fcast.receiver || true   # fresh install
    else
        osmc-addon-ctl update service.fcast.receiver || true              # upgrade: keeps the user's on/off choice
    fi ;;
esac
```

`prerm`:
```sh
[ "$1" = remove ] && osmc-addon-ctl disable service.fcast.receiver || true
```

`postrm` (files are gone now, so Kodi drops the add-on on rescan):
```sh
case "$1" in remove|purge) osmc-addon-ctl remove service.fcast.receiver || true ;; esac
```

Keep the `|| true`: exit code 4 (queued) is a normal outcome during an install.

## Bootstrap note

Kodi registers add-ons it finds on disk as *disabled*, and on a first install the
only thing that could ask a running Kodi to rescan is the service itself. So the
first install of `osmc-addon-ctl` becomes live at the next mediacenter start
(`ExecStartPre` enables it); on an image where Kodi has never run there may be one
extra start before it is enabled.

Since OSMC builds the `mediacenter` package, the cleanest fix is to list the
service in Kodi's `system/addon-manifest.xml` as an optional system add-on:

```xml
<addon optional="true">service.osmc.addonctl</addon>
```

Kodi then enables it on its own from the first start, and the user can still
disable it.

## OSMC build integration

In this source tree, `package/osmc-addon-ctl` builds the all-architecture Debian
package. The Kodi package depends on it, so the command, service add-on, tmpfiles
configuration, and `mediacenter.service` drop-in ship together by default. The
Kodi manifest patch lists the service as optional, preserving the user's ability
to disable it. The controller package deliberately does not depend on Kodi, so
the Kodi-to-controller package dependency is not circular.
