# -*- coding: utf-8 -*-
"""
    What the Mounts and Shares folder, its editor and its folder watcher share that is the
    app's own: its add-on, action group, texts and icon, and the states of a mount or a
    share. Everything generic (dialogs, the busy spinner, redrawing the folder, talking to
    the backend) comes from the app.osmc core in osmccommon.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os

import xbmcaddon

from osmccommon import osmc_ui
from osmccommon.osmc_ui import (COLOUR_ERROR, COLOUR_MUTED, COLOUR_OK, COLOUR_WARN, Busy,  # noqa: F401
                                coloured)

ADDON_ID = 'script.module.osmcsetting.remotestorage'
MODULE_ID = 'osmcremotestorage'
# the app's actions in osmc-actiond (/usr/lib/osmc-actiond/groups.d/remotestorage.json)
GROUP = 'remotestorage'

# the app's icon (resources/media/icon.png), for its notifications
ICON = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'media',
                                     'icon.png'))

# the helper's states of a mount or a share: colour, string id
STATES = {
    'mounted': (COLOUR_OK, 32089),
    'ready': (COLOUR_WARN, 32090),
    'failed': (COLOUR_ERROR, 32091),
    'disabled': (COLOUR_MUTED, 32092),
    'shared': (COLOUR_OK, 32093),
    'inactive': (COLOUR_MUTED, 32094),
}
ACTIVE_STATES = ('mounted', 'shared')

_addon = None


def addon():
    global _addon
    if _addon is None:
        _addon = xbmcaddon.Addon(ADDON_ID)
    return _addon


def lang(string_id):
    return addon().getLocalizedString(string_id)


def show_result(heading, message, warnings):
    """A notification with the app's icon when all is fine, an OK dialog with warnings."""
    osmc_ui.show_result(heading, message, warnings, ICON)


def state_label(item, coloured_text=False):
    """The helper's state of a mount or a share, as text."""
    colour, string_id = STATES.get(item.get('state'), STATES['disabled'])
    return coloured(lang(string_id), colour) if coloured_text else lang(string_id)


def refresh_folder():
    """Redraw the folder after a change made from it (the folder watcher then does not)."""
    osmc_ui.refresh_folder(MODULE_ID)
