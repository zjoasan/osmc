# -*- coding: utf-8 -*-
"""
    Small helpers shared by the VPN window, the editor and the Programs-menu toggle.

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
EXPECTED_PROP = 'OSMCVPN.Expected'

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


def mark_expected():
    """Tell the status service that the next state change is intended (no 'connection lost' popup)."""
    HOME.setProperty(EXPECTED_PROP, str(time.time()))


class Busy(object):
    """Context manager showing Kodi's busy spinner during slow helper calls."""

    def __enter__(self):
        xbmc.executebuiltin('ActivateWindow(busydialognocancel)')
        return self

    def __exit__(self, *exc):
        xbmc.executebuiltin('Dialog.Close(busydialognocancel)')
        return False
