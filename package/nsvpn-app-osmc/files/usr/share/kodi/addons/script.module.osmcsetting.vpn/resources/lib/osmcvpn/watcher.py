# -*- coding: utf-8 -*-
"""
    Run by the My OSMC settings service every few seconds: while a VPN folder shows,
    refresh it when a VPN starts or stops, or the profiles change, without the folder
    having done it (a dropped tunnel, the VPN on/off add-on, a job that ended in the
    background, nsvpnctl or osmc-action over SSH).

    Needs no root: it looks at the VPN units with systemctl, at the modification times of
    the helper's world-readable state files and of nsvpn-monitor's status.json (which also
    sees a WireGuard tunnel lose or regain contact), and at osmc-actiond's change stamp of
    the "vpn" group. The loop itself is the app.osmc core's FolderWatcher.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
import subprocess

from osmccommon.osmc_watcher import FolderWatcher, actiond_stamp

from .common import GROUP, MODULE_ID

UNIT_PATTERNS = ('openvpn-client@osmcvpn-*', 'wg-quick@osmcwg*', 'nsvpn@*')
STATE_FILES = ('/etc/osmc-vpn/profiles.json', '/etc/osmc-vpn/routing.json',
               '/run/osmc-vpn/status.json')


def modified(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def units():
    try:
        output = subprocess.run(['systemctl', 'list-units', '--all', '--plain', '--no-legend',
                                 '--no-pager'] + list(UNIT_PATTERNS),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                universal_newlines=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        output = ''
    # unit, load, active, sub
    return tuple(sorted(' '.join(line.split()[:4]) for line in output.splitlines() if line.strip()))


class Watcher(FolderWatcher):
    MODULE_ID = MODULE_ID
    INTERVAL = 5

    def showing(self, params):
        # every VPN folder (OpenVPN, WireGuard, Routing), not a menu or an action
        return params.get('module') == MODULE_ID and 'action' not in params

    def signature(self):
        """ What the VPN folders show, as far as it can be seen without root """
        return units(), tuple(modified(path) for path in STATE_FILES), actiond_stamp(GROUP)
