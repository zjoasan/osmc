# -*- coding: utf-8 -*-
"""
    Run by the My OSMC settings service every few seconds: while a Mounts and Shares folder
    shows, refresh it when a mount or a share changes without the folder having done it
    (Kodi opening a mount, a NAS going away, Samba started in Services, a "Mount now" that
    ended in the background, a change over SSH).

    Needs no root: it reads the managed unit files (world-readable), asks systemctl for
    their state and Samba's and the NFS server's, looks at the modification times of the
    share files and of the kernel's NFS export table, and at osmc-actiond's change stamp of
    the "remotestorage" group. The loop itself is the app.osmc core's FolderWatcher.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
import subprocess

from osmccommon.osmc_watcher import FolderWatcher, actiond_stamp

from .common import GROUP, MODULE_ID

UNIT_DIR = '/etc/systemd/system'
MARKER_PREFIX = '# Managed by script.module.osmcsetting.remotestorage'
STATE_FILES = ('/etc/samba/smb-remotestorage.conf', '/etc/exports.d/remotestorage.exports',
               '/var/lib/nfs/etab')
SERVICES = ('smbd.service', 'nfs-server.service')


def modified(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def is_managed(path):
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            return handle.read(len(MARKER_PREFIX)) == MARKER_PREFIX
    except (OSError, UnicodeError):
        return False


def active_states(units):
    try:
        return tuple(subprocess.run(['systemctl', 'is-active'] + list(units),
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    universal_newlines=True, timeout=5).stdout.split())
    except (OSError, subprocess.SubprocessError):
        return ()


class Watcher(FolderWatcher):
    MODULE_ID = MODULE_ID
    INTERVAL = 5

    def __init__(self):
        super(Watcher, self).__init__()
        self.unit_dir_mtime = None
        self.units = ()

    def managed_units(self):
        """ The managed .mount and .automount units; the unit folder is read again only
            when it changed (the helper replaces files, which changes the folder) """
        mtime = modified(UNIT_DIR)
        if mtime != self.unit_dir_mtime:
            self.unit_dir_mtime = mtime
            units = []
            try:
                names = sorted(os.listdir(UNIT_DIR))
            except OSError:
                names = []
            for name in names:
                if name.endswith('.mount') and is_managed(os.path.join(UNIT_DIR, name)):
                    base = name[:-len('.mount')]
                    units += [base + '.mount', base + '.automount']
            self.units = tuple(units)
        return self.units

    def signature(self):
        """ What the folders show, as far as it can be seen without root """
        units = self.managed_units()
        return (units, active_states(units + SERVICES),
                tuple(modified(os.path.join(UNIT_DIR, unit)) for unit in units),
                tuple(modified(path) for path in STATE_FILES),
                actiond_stamp(GROUP))
