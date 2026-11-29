# Remote Storage – a My OSMC module

Create, edit and remove **SMB/NFS network mounts** and **Samba/NFS shares** from Kodi, with an icon in My OSMC.

## Install

1. Zip the folder (or use the provided zip) and in Kodi choose **Add-ons → Install from zip file** ("Unknown sources" must be enabled).
2. Add the icon to My OSMC over SSH:
   ```
   sudo bash ~/.kodi/addons/script.module.osmcsetting.remotestorage/tools/install.sh
   sudo systemctl restart mediacenter
   ```
   This makes two small, reversible edits to My OSMC (`service.osmc.settings`), because My OSMC only shows modules from a hardcoded list:
   - It adds an optional `<import>` to My OSMC's `addon.xml`.
   - It adds `"osmcremotestorage"` to `known_modules_order`.

   It also installs an apt hook that re-applies the patch after OSMC updates overwrite those files. To undo everything, run `sudo bash .../tools/install.sh --remove`.

Without step 2 you can still open the module from a menu item or favourite:
`RunScript(special://home/addons/script.module.osmcsetting.remotestorage/resources/lib/launcher.py)`

## Using it

- **Tabs.** Mounts and Shares switch as soon as you move onto them.
- **Selecting an entry.** Press OK on an entry to select it, which marks it with an accent bar. This enables **Edit** and **Delete**; both are greyed out until something is selected. The Menu/C key on an entry gives the same actions.
- **New / Edit.** These open a dialog with one row per setting. Press OK on a row to change it. **Check** tests the settings without changing anything: a test mount for mounts, a folder and `testparm` check for shares. **Store** writes the settings; if they haven't passed a check, it asks first.
- **Browse server.** On the Share/Export row this lists shares via `smbclient -L` or `showmount -e`, when those tools are installed.
- **Delete.** Asks twice: "Delete X?" and then "Are you really sure?". The second question focuses **Keep** by default.

## What it writes (and nothing else)

| Item | File(s) |
|---|---|
| Mount | `/etc/systemd/system/<escaped-path>.mount` + `.automount` (automount, so a NAS that is off never blocks boot) |
| SMB password | `/etc/remotestorage/<name>.cred`, mode 0600, root only |
| Samba share | `/etc/samba/smb-remotestorage.conf`, plus one `include =` line in OSMC's `/etc/samba/smb-shares.conf` |
| NFS export | `/etc/exports.d/remotestorage.exports`, then `exportfs -ra` |

Every file carries a "Managed by" marker. The module lists and changes only its own entries, so your fstab, udisks-glue automounts and hand-written shares are never touched.

## Requirements

- **SMB mounts:** `cifs-utils` (`mount.cifs`).
- **NFS mounts:** `nfs-common`.
- **Samba shares:** "Samba (SMB) Server" from the My OSMC App Store.
- **NFS shares:** `sudo apt install nfs-kernel-server`.
- **Optional, for Browse server:** `smbclient`.

`install.sh` tells you which of these are missing.

## Design

The GUI runs as `osmc` and never touches the system itself. Every change goes through `resources/bin/remotestorage_helper.py`, which runs with `sudo -n` (the osmc user has passwordless sudo) and exchanges JSON over stdin/stdout.

The helper re-validates every field, uses argument lists only (never a shell), writes files atomically, and serialises store/delete operations with a lock.

**Optional hardening.** If you ever restrict the osmc user's sudo rights, install a root-owned copy of the helper, allow only that path in sudoers, and point `helper_path()` in `helper_client.py` at it.

## Tests

`python3 tests/test_helper.py` runs the helper tests: validation, unit and share rendering, and store/edit/delete round trips in a sandbox. It needs neither root nor Kodi.
