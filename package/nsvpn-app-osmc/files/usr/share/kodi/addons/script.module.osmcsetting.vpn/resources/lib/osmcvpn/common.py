# -*- coding: utf-8 -*-
"""
    What the VPN folder, the editors, the folder watcher and the Programs-menu toggle share
    that is the VPN app's own: its add-on, texts and icons, and the states of a profile or a
    VPN namespace. Everything generic (dialogs, the busy spinner, redrawing the folder,
    talking to the backend) comes from the app.osmc core in osmccommon.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os

import xbmcaddon
import xbmcvfs

from osmccommon import osmc_ui
from osmccommon.osmc_ui import (COLOUR_ERROR, COLOUR_MUTED, COLOUR_OK, COLOUR_WARN, HOME,  # noqa: F401
                                Busy, coloured, yesno_default_no)

ADDON_ID = 'script.module.osmcsetting.vpn'
MODULE_ID = 'osmcvpn'
GROUP = 'vpn'  # the app's actions in osmc-actiond (/usr/lib/osmc-actiond/groups.d/vpn.json)

# the helper's states of a profile or a VPN namespace: colour, string id
STATES = {
    'connected': (COLOUR_OK, 32092),
    'connecting': (COLOUR_WARN, 32093),
    'waiting': (COLOUR_WARN, 32094),
    'failed': (COLOUR_ERROR, 32095),
    'disconnected': (COLOUR_MUTED, 32096),
}
ACTIVE_STATES = ('connected', 'connecting', 'waiting')

_addon = None


def addon():
    global _addon
    if _addon is None:
        _addon = xbmcaddon.Addon(ADDON_ID)
    return _addon


def lang(string_id):
    return addon().getLocalizedString(string_id)


def addon_path():
    return xbmcvfs.translatePath(addon().getAddonInfo('path'))


def media(name):
    return os.path.join(addon_path(), 'resources', 'media', name)


def notify(heading, message, icon=None, time_ms=4000):
    osmc_ui.notify(heading, message, icon or media('icon.png'), time_ms)


def show_result(heading, message, warnings, icon=None):
    """A notification (with the VPN icon) when all is fine, an OK dialog with warnings."""
    osmc_ui.show_result(heading, message, warnings, icon or media('icon.png'))


def state_label(item, coloured_text=False):
    """The helper's state of a profile or namespace, as text."""
    colour, string_id = STATES.get(item.get('state'), STATES['disconnected'])
    return coloured(lang(string_id), colour) if coloured_text else lang(string_id)


def is_active(item):
    return item.get('state') in ACTIVE_STATES


def refresh_folder():
    """Redraw the VPN folder after a change made from it (the watcher then does not)."""
    osmc_ui.refresh_folder(MODULE_ID)
