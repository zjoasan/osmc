# Hand-over: mounts-and-shares-app-osmc 2.1.0 on the app.osmc core

Mounts and Shares no longer uses sudo. The Kodi module asks osmc-actiond, and osmc-actiond runs the
same root helper for the action group `remotestorage`. The Kodi side is built on the module kit in
`script.module.osmccommon`, so the module keeps only what is Mounts and Shares' own.

## What changed since 2.0.2

| Where | Change |
|---|---|
| `files/usr/lib/osmc-actiond/groups.d/remotestorage.json` | New: the action group (exec, the existing helper). Offers version, list, discover, check, store, delete, mount; store/delete/mount locked, mount async |
| `files/etc/sudoers.d/mounts-and-shares` | Removed; `preinst`, `postinst` and `postrm` remove the conffile with `dpkg-maintscript-helper rm_conffile … 2.1.0~` (checked: dpkg says "Removing obsolete conffile") |
| `remotestorage-helper` | 2.1.0. No sudo/`SUDO_USER` (`owner()` is Kodi's user `osmc`). `@progress` lines when osmc-actiond runs it. SIGTERM (timeout, Cancel) unwinds, so a test mount is unmounted even when stopped mid-mount. Tracebacks also go to stderr (`osmc-action logs`). New table `ROOT_ONLY_ACTIONS` = notify_failures, migrate: run as root directly, not offered by the group |
| `osmcremotestorage/helper_client.py` | Removed: `osmc_actions` from the core does this |
| `common.py` | Only the app's own: ids, group, icon, states, `lang`, `show_result` with the app icon |
| `plugin.py` | `FolderPlugin` (crash guard, items, context menus, backend calls). Mount now is a job (`osmc_actions.run_job`): progress dialog, Cancel = background + notification. Delete asks twice with `osmc_ui.confirm(twice=…)` |
| `editor.py` | `EntryEditor(FieldEditor)`. Own parts only: rows that follow the values, "needs X" on Type, Browse server (REMOTE kind), mount point following the name, NFS default version, empty password for guest mounts. FOLDER, BOOL, CHOICE, PASSWORD, Check/Store and the discard question come from the core |
| `watcher.py` | `FolderWatcher`; signature = managed units, their states, file mtimes, plus `actiond_stamp("remotestorage")` |
| `osmc/osmc_setting.py` | `FolderSettingClass` |
| `strings.po` | 21 strings the core has now removed (Check, Store, Yes/No, Not set, Browse…, discard question…); new 32113 "Mounting %s…" |
| `DEBIAN/control` | Depends on osmc-actiond (>= 1.0.0), mediacenter-addon-osmc (>= 3.0.808), osmc-addon-ctl; no sudo |
| `postrm` | Also deletes `__pycache__` that Kodi wrote in the add-on folder, then empty folders |
| Layout | `test/` (was `tests/`), `doc/` (README.md moved here), `deb/` (build output), `LICENSES/` in the add-on |
| `build.sh`, `Makefile` | Builds into `deb/`: `mounts-and-shares-app-osmc_2.1.0_all.deb` plus `rbp4-`/`vero5-mounts-and-shares-app-osmc.json`; runs both tests first; `make test` runs both |

Tested here: `test/test_helper.py` (40 tests) and `test/test_mounts_and_shares.py` (32 tests, real
osmc-actiond in a thread; as root it also runs the real helper through osmc-actiond). With dpkg: install of
2.0.2, upgrade to 2.1.0 (sudoers file removed, `helper_client.py` gone), `osmc-actiond --check` on the
installed group file, remove (Kodi's `__pycache__` cleaned up), purge, and a fresh install of 2.1.0.

The .deb in `deb/` was built on Ubuntu with xz compression (`DPKG_DEB_COMPRESSOR_TYPE=xz`), as Debian
builds it; Ubuntu's default (zstd) is not readable by older dpkg.

## Putting it on the Appstore branch (on the Vero, in ~/osmc)

Copy the zip to the Vero first, e.g. to `~/mounts-and-shares-app-osmc-2.1.0.zip`.

    cd ~/osmc
    git checkout Appstore
    git status                                 # should say: nothing to commit, working tree clean

    rm -rf /tmp/ms && mkdir /tmp/ms
    unzip -q ~/mounts-and-shares-app-osmc-2.1.0.zip -d /tmp/ms

    # what the branch has that the zip does not (it will be deleted):
    diff -rq /tmp/ms/package/mounts-and-shares-app-osmc package/mounts-and-shares-app-osmc | grep "^Only in package/"

Expected, and all removed on purpose: `README.md` (now `doc/README.md`), `tests` (now `test`),
`files/etc/sudoers.d` and `helper_client.py`. If anything else shows up, stop and ask.

    rm -rf package/mounts-and-shares-app-osmc
    cp -a /tmp/ms/package/mounts-and-shares-app-osmc package/
    rm -rf package/mounts-and-shares-app-osmc/deb    # the .deb stays in the zip, not in git
    git add -A package/mounts-and-shares-app-osmc
    git status                                 # check the list
    git commit -m "mounts-and-shares-app-osmc 2.1.0: on the app.osmc core (osmc-actiond, no sudo)"
    git push myosmc Appstore

`git add -A` also records the deletions and the moves. `deb/` is not committed: the .deb travels only in
the zip (the OSMC tree's `.gitignore` allows no per-folder `.gitignore`, so it is left out by hand).

## Installing on the Vero

Needs the core v3 installed first: osmc-actiond 1.0.0, mediacenter-addon-osmc 3.0.808, osmc-addon-ctl.

    cd ~/osmc/package/mounts-and-shares-app-osmc
    sudo apt install ./deb/mounts-and-shares-app-osmc_2.1.0_all.deb

Or rebuild there first: `make` (builds into `deb/`; needs `../osmc-actiond` and `../mediacenter-addon-osmc`
next to it for the tests, which the clone has).

## Worth checking on the device

1. `ls /etc/sudoers.d/` has no `mounts-and-shares` any more; `osmc-action status` lists the group
   `remotestorage`.
2. My OSMC > Mounts and Shares: both folders draw, counts in the root folder are right.
3. A mount that is not mounted: Mount now shows a progress dialog with the helper's steps
   ("Starting the automount…", "Mounting //nas/…"). Try Cancel once: "Still running in the background",
   then a notification at the end.
4. Mount now with the NAS off: the error dialog says why (e.g. Host is down); there is no second
   notification from remotestorage-notify (quiet period).
5. Editor: New mount > Share > Browse server… lists the shares; Check, then Store. Edit an existing
   SMB mount: Password says "Stored (unchanged)" and stays working after Store.
6. A Samba share and an NFS share: store, edit, delete (asks twice, the second time with Keep focused).
7. Change something over SSH (`osmc-action call remotestorage delete kind=share name=…`) while the folder
   shows: it redraws within about 5 s.
8. `osmc-action logs --group remotestorage` shows what ran.

## Notes for the core (not changed here)

- Store in the editor is still a call behind the busy spinner (as in nsvpn). To run it as a job with a
  progress bar, `osmc_actions.run_job` would need a mode that raises `ActionError` instead of showing it
  and tells "left in the background" apart from "failed" (mediacenter-addon-osmc 3.0.809).
- `osmc_actiond_client._UnixConnection.connect()` does not close its socket when `connect()` fails
  (osmc-actiond not running): a ResourceWarning in the tests, harmless in Kodi.
- mediacenter-addon-osmc's postinst runs `chown -R osmc:osmc /usr/share/kodi/addons/script.module.osmc*`,
  which also takes every app add-on (`script.module.osmcsetting.<app>`). Harmless as long as nothing root
  runs from an add-on folder (true for all apps so far); the apps' postrm removes the `__pycache__` that
  follows from it.
- If OSMC's build server expects the .deb next to `build.sh`, set `OUT="."` in `build.sh`.
