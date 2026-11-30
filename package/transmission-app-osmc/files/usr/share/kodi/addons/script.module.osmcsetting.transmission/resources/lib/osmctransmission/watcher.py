# -*- coding: utf-8 -*-
"""
    Run by the My OSMC settings service every few seconds: while the Transmission folder
    shows, redraw it when what it shows changed (progress, speeds, a torrent finishing or
    added in the web interface, Transmission started or stopped, a job ending in the
    background). Speeds and percentages are compared coarsely, so an idle list stays still.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

from osmccommon import osmc_actions
from osmccommon.osmc_watcher import FolderWatcher, actiond_stamp

GROUP = 'transmission'


def coarse(speed):
    """A speed to two significant digits: 1234567 and 1250000 read the same."""
    speed = int(speed or 0)
    if speed < 1000:
        return 0
    digits = len(str(speed)) - 2
    return round(speed, -digits)


class Watcher(FolderWatcher):
    MODULE_ID = 'osmctransmission'
    INTERVAL = 4

    def signature(self):
        stamp = actiond_stamp(GROUP)
        try:
            listing = osmc_actions.call(GROUP, 'list', timeout=20)
        except osmc_actions.ActionError as error:
            return stamp, 'error', error.code
        session = listing.get('session') or {}
        torrents = tuple(sorted((t.get('id'), t.get('state'), int(t.get('percent') or 0),
                                 coarse(t.get('down')), coarse(t.get('up')))
                                for t in listing.get('torrents', [])))
        return (stamp, listing.get('state'), session.get('alt_enabled'), session.get('down_limited'),
                session.get('up_limited'), coarse(session.get('down_speed')), coarse(session.get('up_speed')),
                torrents)
