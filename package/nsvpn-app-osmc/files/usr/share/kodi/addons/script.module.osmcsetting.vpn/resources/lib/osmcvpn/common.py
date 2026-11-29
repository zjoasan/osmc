# -*- coding: utf-8 -*-
"""
    Small helpers shared by the VPN folder, the editors, the folder watcher and the
    Programs-menu toggle.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
import time

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON_ID = 'script.module.osmcsetting.vpn'

COLOUR_OK = 'ff7ac943'
COLOUR_WARN = 'ffe0b074'
COLOUR_ERROR = 'ffd46a6a'
COLOUR_MUTED = '66ffffff'

ACTION_PREVIOUS_MENU = 10
ACTION_NAV_BACK = 92
ACTION_CONTEXT_MENU = 117
ACTION_MOUSE_RIGHT_CLICK = 101
CLOSE_ACTIONS = (ACTION_PREVIOUS_MENU, ACTION_NAV_BACK)
CONTEXT_ACTIONS = (ACTION_CONTEXT_MENU, ACTION_MOUSE_RIGHT_CLICK)

HOME = xbmcgui.Window(10000)
REFRESHED_PROP = 'OSMCVPN.Refreshed'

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


def coloured(text, colour):
    return '[COLOR %s]%s[/COLOR]' % (colour, text)


def notify(heading, message, icon=None, time_ms=4000):
    xbmcgui.Dialog().notification(heading, message or '', icon or media('icon.png'), time_ms)


def show_result(heading, message, warnings, icon=None):
    """Notification when all is fine, an OK dialog when there are warnings."""
    if warnings:
        text = (message + '[CR][CR]' if message else '') + '[CR]'.join('- ' + w for w in warnings)
        xbmcgui.Dialog().ok(heading, text)
    else:
        notify(heading, message, icon)


def yesno_default_no(heading, text, nolabel, yeslabel):
    """Yes/no dialog with focus on 'no' where Kodi supports it (Kodi 20+)."""
    dialog = xbmcgui.Dialog()
    try:
        return dialog.yesno(heading, text, nolabel=nolabel, yeslabel=yeslabel,
                            defaultbutton=xbmcgui.DLG_YESNO_NO_BTN)
    except (TypeError, AttributeError):
        return dialog.yesno(heading, text, nolabel=nolabel, yeslabel=yeslabel)


def state_label(item, coloured_text=False):
    """The helper's state of a profile or namespace, as text."""
    colour, string_id = STATES.get(item.get('state'), STATES['disconnected'])
    return coloured(lang(string_id), colour) if coloured_text else lang(string_id)


def is_active(item):
    return item.get('state') in ACTIVE_STATES


def refresh_folder():
    """Redraw the VPN folder after a change made from it; the folder watcher then takes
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
