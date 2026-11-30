# mounts-and-shares-app-osmc – Mounts and Shares for OSMC

One package, installed from **My OSMC > App Store** (or `sudo apt install mounts-and-shares-app-osmc`), gives:

| Part | Where | What |
|---|---|---|
| `script.module.osmcsetting.remotestorage` | **My OSMC > Mounts and Shares** | Mounts and Shares folders: create, check, mount, edit and delete SMB/NFS mounts and Samba/NFS shares |
| `remotestorage-helper` | `/usr/lib/mounts-and-shares` | The root helper, run by osmc-actiond for the module |
| `remotestorage.json` | `/usr/lib/osmc-actiond/groups.d` | The action group "remotestorage": which helper actions the module may ask for |
| `remotestorage-notify.service` | systemd | Started by a mount unit that fails; reports it in Kodi through `osmc-notify` |

It is an app on the **app.osmc core**: osmc-actiond (the root action backend), the module kit in
`script.module.osmccommon` (folder, watcher, editor, dialogs; mediacenter-addon-osmc 3.0.808 and later) and
osmc-addon-ctl. The package brings everything that is Mounts and Shares' own; before it is installed there is
no trace of it in Kodi or My OSMC.

The add-on ships unpacked in `/usr/share/kodi/addons` and is registered and enabled with `osmc-addon-ctl`.
My OSMC finds it as an *extra module* (any enabled `script.module.osmcsetting.*` add-on with a
`<package>/osmc/osmc_setting.py`, see `service.osmc.settings/resources/lib/osmcsettings/extra_modules.py`)
and lists **Mounts and Shares** after its own modules. The postinst sends `refresh_modules` to My OSMC, so
the icon appears without restarting Kodi.

The add-on id, the module id `osmcremotestorage` and the file names below still say *remotestorage*, the
module's first name: mounts and shares made with version 1 keep working and stay editable.

## Using it

**My OSMC > Mounts and Shares** is a folder drawn by the skin, like Network and VPN:

- **Mounts** lists the network mounts with their state: *Mounted*, *Ready, mounts on access*, *Failed* or
  *Disabled*. A failed mount shows why in its details. Selecting one offers **Mount now** (when it is not
  mounted), **Edit** and **Delete**; the context menu has the same. **New mount…** opens the editor.
- **Mount now** runs as a job behind a progress dialog that shows the helper's steps. **Cancel** leaves it
  running in the background; a notification tells how it ended.
- **Shares** lists the folders shared from this device, *Shared* or *Not active* (with the reason, e.g.
  Samba is off). Selecting one offers **Edit** and **Delete**. **New share…** opens the editor.
- The editor is a list of settings, each with a hint, then **Check** and **Store**:
  - Rows that do not apply are left out: Password and Domain appear once a Username is set, Allowed users
    only without Guest access. A type whose tools are missing says so on the Type row ("needs nfs-common").
  - **Browse server…** on the Share/Export row lists the server's shares with `smbclient -L` or
    `showmount -e`, when those are installed.
  - **Check** tests without changing anything: a test mount for mounts, a folder and `testparm` check for
    shares. **Store** writes the settings and mounts or shares at once; it asks first if they have not
    passed a check. Leaving with unsaved changes asks first, too.
  - After storing a Samba share, Store checks that Samba really serves it, by connecting to it on this
    device the way a client does (anonymously, so no password is needed). Samba re-reads a changed
    configuration for every new connection, so a stored share is served at once; Store never restarts
    Samba, which would disconnect everyone using it. A device that already has this one open may show
    its old list of shares until it refreshes or reconnects.
- **Delete** asks twice; the second question focuses **Keep**.

The folder refreshes itself while it shows when a mount or share changes elsewhere: Kodi opening a mount,
a server going away, Samba switched on in Services, a change over SSH.

## Notifications

A managed mount unit has `OnFailure=remotestorage-notify.service`. When a mount fails, e.g. because the NAS
is off when Kodi opens it, that service queues a notification with `osmc-notify`, which My OSMC shows in
Kodi: *Could not mount movies: Host is down*. Each mount is reported at most once an hour, and not while
My OSMC itself reports the result of a mount it just started. Notifications Kodi has not shown within 10
minutes are dropped. Set `NOTIFY=none` in `/etc/default/mounts-and-shares` to turn them off.

## What it writes (and nothing else)

| Item | File(s) |
|---|---|
| Mount | `/etc/systemd/system/<escaped-path>.mount` + `.automount` (automount, so a NAS that is off never blocks boot) |
| SMB password | `/etc/remotestorage/<name>.cred`, mode 0600, root only |
| Samba share | `/etc/samba/smb-remotestorage.conf`, plus one `include =` line in OSMC's `/etc/samba/smb-shares.conf` |
| NFS export | `/etc/exports.d/remotestorage.exports`, then `exportfs -ra` |

Every file starts with `# Managed by script.module.osmcsetting.remotestorage`. The module lists and changes
only its own entries, so your fstab, udisks-glue automounts and hand-written shares are never touched.

Removing the package, even with purge, leaves the mounts and shares in place: they work without it. To
remove one by hand, stop and disable its `.automount`, delete both unit files and its `.cred` file, or
delete its block from the share file.

## Requirements

- **SMB mounts:** `cifs-utils` (a dependency).
- **NFS mounts:** `nfs-common` (recommended).
- **Samba shares:** **Samba (SMB) Server** from the My OSMC App Store.
- **NFS shares:** `sudo apt install nfs-kernel-server`.
- **Browse server…** and the Samba share check: `smbclient` (a dependency) for SMB, `showmount` from
  `nfs-common` for NFS.

## Upgrading from 2.0.x

2.0.x ran the helper with `sudo`. 2.1.0 removes `/etc/sudoers.d/mounts-and-shares` (`dpkg-maintscript-helper
rm_conffile`; a copy you edited is kept as `mounts-and-shares.dpkg-bak`, which sudo ignores). Mounts, shares
and stored passwords are untouched.

## Upgrading from the zip version (1.x)

The postinst cleans up what `tools/install.sh` did: it removes the apt hook
(`/etc/apt/apt.conf.d/99-osmc-remotestorage`, `/usr/local/sbin/osmc-remotestorage-myosmc-hook`) and the
import it added to My OSMC's `addon.xml`, and moves a copy in `~osmc/.kodi/addons` to `~osmc/.kodi/temp`,
because Kodi would load it instead of the packaged add-on. It then rewrites the units of existing mounts the
way this version writes them (`remotestorage-helper migrate`); mounts in use stay mounted.

## Design

The module runs as `osmc` and never touches the system itself, nor runs anything as root. Every change is an
action of the group **remotestorage**, which osmc-actiond runs as root:

    /usr/lib/mounts-and-shares/remotestorage-helper <action>     one JSON object in, one out

| Action | Options in `remotestorage.json` | Used for |
|---|---|---|
| `list`, `discover` | 90 s, 40 s | the folders; **Browse server…** (`smbclient -L`, `showmount -e`) |
| `check` | 90 s | **Check** in the editor (a test mount, or Samba's own check) |
| `store`, `delete` | 240 s, 150 s, locked | **Store** and **Delete** |
| `mount` | 150 s, locked, async | **Mount now**, as a job with progress (`@progress` lines on stderr) |
| `version` | 10 s | checks |

`notify_failures` (remotestorage-notify.service) and `migrate` (the postinst) are run as root directly and are
not in the group: the module has no use for them, so nobody can ask osmc-actiond for them.

osmc-actiond allows only root and the `osmc` group on its socket, runs only root-owned helpers listed in a
root-owned group file, and gives the helper a clean environment. The helper re-validates every field, uses
argument lists only (never a shell), writes files atomically, and serialises store, delete, mount and migrate
with its own lock as well (the postinst does not go through osmc-actiond). A timeout or Cancel stops it with
SIGTERM, and it still cleans up: a test mount is unmounted, temporary credential files are removed. A mount
that is in use when it is edited or deleted is detached lazily: what is playing from it keeps playing, new
access gets the new settings.

After `store`, `delete` and `mount`, osmc-actiond touches `/run/osmc-actiond/changed/remotestorage`; the
folder watcher looks at that, at the managed unit files and their states, and at the share files, so a
folder that shows is redrawn when something changes, without root.

To look at it over SSH:

    osmc-action call remotestorage list kind=mount
    osmc-action call --async --wait remotestorage mount name=movies
    osmc-action logs --group remotestorage          # what ran and how it ended (failures with stderr)

## The package folder

| Folder | What |
|---|---|
| `files/` | everything that goes into the .deb, the Kodi add-on included |
| `test/` | `test_helper.py` (the helper, in a sandbox) and `test_mounts_and_shares.py` (end to end on the core) |
| `doc/` | this README (installed as `/usr/share/doc/mounts-and-shares-app-osmc/README.md`) and HANDOVER.md |
| `deb/` | what `make` builds: the .deb and the App Store entries (`rbp4-…json`, `vero5-…json`); not committed |

## Tests

`make test` runs both. They need neither root nor Kodi, but they need the sibling folders of the OSMC tree,
`../osmc-actiond` and `../mediacenter-addon-osmc`:

- `test/test_helper.py`: validation, error messages, unit and share rendering, store/edit/mount/delete round
  trips, failure reports, the Samba share check, the 1.x migration, cleaning up when stopped, in a sandbox.
- `test/test_mounts_and_shares.py`: the real osmc-actiond (in a thread) with the group file, a stand-in
  helper speaking the same protocol, and the real module on the Kodi stubs: the folders, Mount now as a job
  (progress, failure, left in the background), Delete, the editor (Browse server, kept password, guest,
  missing tools, a failed check, shares), the watcher; that the group offers exactly the helper's actions
  except the root-only ones; one version everywhere, no sudo left, no missing or unused strings. Run as root,
  it also has osmc-actiond run the real helper.

`build.sh` runs them and refuses to package when one fails.
