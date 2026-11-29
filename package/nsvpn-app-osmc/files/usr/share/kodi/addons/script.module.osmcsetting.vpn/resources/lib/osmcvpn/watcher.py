# -*- coding: utf-8 -*-
"""
    Run by the My OSMC settings service every few seconds: while a VPN folder shows,
    refresh it when a VPN starts or stops, or the profiles change, without the folder
    having done it (a dropped tunnel, the VPN on/off add-on, nsvpnctl over SSH).

    Needs no root: it looks at the VPN units with systemctl and at the modification
    times of the helper's world-readable state files and of nsvpn-monitor's status.json
    (which also sees a WireGuard tunnel lose or regain contact).

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
import subprocess
import time
from urllib.parse import parse_qsl

import xbmc

from .common import HOME, REFRESHED_PROP

MODULE_ID = 'osmcvpn'
BASE_URL = 'plugin://service.osmc.settings/'

UNIT_PATTERNS = ('openvpn-client@osmcvpn-*', 'wg-quick@osmcwg*', 'nsvpn@*')
STATE_FILES = ('/etc/osmc-vpn/profiles.json', '/etc/osmc-vpn/routing.json',
               '/run/osmc-vpn/status.json')
CHECK_INTERVAL = 5  # seconds between checks while the folder shows


def showing_folder(folder_path):
    """ Whether the folder showing is one of the VPN folders """
    if not folder_path.startswith(BASE_URL):
        return False
    query = folder_path[len(BASE_URL):].lstrip('?')
    return dict(parse_qsl(query)).get('module') == MODULE_ID


def modified(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def signature():
    """ What the VPN folders show, as far as it can be seen without root """
    try:
        output = subprocess.run(['systemctl', 'list-units', '--all', '--plain', '--no-legend',
                                 '--no-pager'] + list(UNIT_PATTERNS),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                universal_newlines=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        output = ''
    # unit, load, active, sub
    units = tuple(sorted(' '.join(line.split()[:4]) for line in output.splitlines() if line.strip()))
    return units, tuple(modified(path) for path in STATE_FILES)


class Watcher(object):

    def __init__(self):
        self.signature = None
        self.last_check = 0
        self.refreshed = HOME.getProperty(REFRESHED_PROP)

    def poll(self):
        if not showing_folder(xbmc.getInfoLabel('Container.FolderPath')):
            self.signature = None
            return

        now = time.time()
        if now - self.last_check < CHECK_INTERVAL:
            return
        self.last_check = now

        current = signature()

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
