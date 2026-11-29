# -*- coding: utf-8 -*-
"""
    Run by the My OSMC settings service every few seconds: while a Mounts and Shares folder
    shows, refresh it when a mount or a share changes without the folder having done it
    (Kodi opening a mount, a NAS going away, Samba started in Services, a change over SSH).

    Needs no root: it reads the managed unit files (world-readable), asks systemctl for
    their state and Samba's and the NFS server's, and looks at the modification times of
    the share files and of the kernel's NFS export table.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
import subprocess
import time
from urllib.parse import parse_qsl

import xbmc

from .common import BASE_URL, HOME, MODULE_ID, REFRESHED_PROP

UNIT_DIR = '/etc/systemd/system'
MARKER_PREFIX = '# Managed by script.module.osmcsetting.remotestorage'
STATE_FILES = ('/etc/samba/smb-remotestorage.conf', '/etc/exports.d/remotestorage.exports',
               '/var/lib/nfs/etab')
SERVICES = ('smbd.service', 'nfs-server.service')
CHECK_INTERVAL = 5  # seconds between checks while the folder shows


def showing_folder(folder_path):
    """ Whether the folder showing is one of the Mounts and Shares folders """
    if not folder_path.startswith(BASE_URL):
        return False
    query = folder_path[len(BASE_URL):].lstrip('?')
    return dict(parse_qsl(query)).get('module') == MODULE_ID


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


class Watcher(object):

    def __init__(self):
        self.signature = None
        self.last_check = 0
        self.refreshed = HOME.getProperty(REFRESHED_PROP)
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

    def current(self):
        """ What the folders show, as far as it can be seen without root """
        units = self.managed_units() + SERVICES
        try:
            states = subprocess.run(['systemctl', 'is-active'] + list(units),
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    universal_newlines=True, timeout=5).stdout.split()
        except (OSError, subprocess.SubprocessError):
            states = []
        files = tuple(modified(os.path.join(UNIT_DIR, unit)) for unit in units[:-len(SERVICES)])
        return units, tuple(states), files, tuple(modified(path) for path in STATE_FILES)

    def poll(self):
        if not showing_folder(xbmc.getInfoLabel('Container.FolderPath')):
            self.signature = None
            return

        now = time.time()
        if now - self.last_check < CHECK_INTERVAL:
            return
        self.last_check = now

        current = self.current()

        refreshed = HOME.getProperty(REFRESHED_PROP)
        if refreshed != self.refreshed:
            # the folder redrew itself after a change made from it: that state is known
            self.refreshed = refreshed
            self.signature = current
            return

        if self.signature is not None and current != self.signature:
            # leave the folder alone while a dialog (an editor, a question) is open;
            # the change is still there to see at the next check
            if xbmc.getCondVisibility('System.HasActiveModalDialog'):
                return
            xbmc.executebuiltin('Container.Refresh')
        self.signature = current
