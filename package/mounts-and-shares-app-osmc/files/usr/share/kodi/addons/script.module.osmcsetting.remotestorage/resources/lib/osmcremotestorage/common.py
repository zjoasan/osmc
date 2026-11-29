# -*- coding: utf-8 -*-
"""
    Small helpers shared by the Mounts and Shares folder, its editors and the folder watcher.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON_ID = 'script.module.osmcsetting.remotestorage'
MODULE_ID = 'osmcremotestorage'
BASE_URL = 'plugin://service.osmc.settings/'
PLUGIN_URL = BASE_URL + '?module=' + MODULE_ID

COLOUR_OK = 'ff7ac943'
COLOUR_WARN = 'ffe0b074'
COLOUR_ERROR = 'ffd46a6a'
COLOUR_MUTED = '66ffffff'

HOME = xbmcgui.Window(10000)
REFRESHED_PROP = 'RemoteStorage.Refreshed'

# the helper's states of a mount or a share: colour, string id
STATES = {
    'mounted': (COLOUR_OK, 32089),
    'ready': (COLOUR_WARN, 32090),
    'failed': (COLOUR_ERROR, 32091),
    'disabled': (COLOUR_MUTED, 32092),
    'shared': (COLOUR_OK, 32093),
    'inactive': (COLOUR_MUTED, 32094),
}

# the module's icon (as My OSMC shows it), the art for the folders and the New… items
ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'osmc', 'FO_Icon.png')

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


def coloured(text, colour):
    return '[COLOR %s]%s[/COLOR]' % (colour, text)


def notify(heading, message, time_ms=4000):
    xbmcgui.Dialog().notification(heading, message or '', media('icon.png'), time_ms)


def show_result(heading, message, warnings):
    """Notification when all is fine, an OK dialog when there are warnings."""
    if warnings:
        text = (message + '[CR][CR]' if message else '') + '[CR]'.join('- ' + w for w in warnings)
        xbmcgui.Dialog().ok(heading, text)
    else:
        notify(heading, message)


def yesno_default_no(heading, text, nolabel, yeslabel):
    """Yes/no dialog with focus on 'no' where Kodi supports it (Kodi 20+)."""
    dialog = xbmcgui.Dialog()
    try:
        return dialog.yesno(heading, text, nolabel=nolabel, yeslabel=yeslabel,
                            defaultbutton=xbmcgui.DLG_YESNO_NO_BTN)
    except (TypeError, AttributeError):
        return dialog.yesno(heading, text, nolabel=nolabel, yeslabel=yeslabel)


def state_label(item, coloured_text=False):
    """The helper's state of a mount or a share, as text."""
    colour, string_id = STATES.get(item.get('state'), STATES['disabled'])
    return coloured(lang(string_id), colour) if coloured_text else lang(string_id)


def refresh_folder():
    """Redraw the folder after a change made from it; the folder watcher then takes
    the new state as known instead of refreshing a second time."""
    HOME.setProperty(REFRESHED_PROP, str(time.time()))
    xbmc.executebuiltin('Container.Refresh')


class Busy(object):
    """Context manager showing Kodi's busy spinner during slow helper calls."""

    def __enter__(self):
        xbmc.executebuiltin('ActivateWindow(busydialognocancel)')
        return self

    def __exit__(self, *exc):
        xbmc.executebuiltin('Dialog.Close(busydialognocancel)')
        return False
