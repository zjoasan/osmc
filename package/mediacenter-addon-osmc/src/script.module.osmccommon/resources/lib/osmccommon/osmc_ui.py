# -*- coding: utf-8 -*-
"""
    Copyright (C) 2014-2026 OSMC

    This file is part of script.module.osmccommon

    SPDX-License-Identifier: GPL-2.0-or-later
    See LICENSES/GPL-2.0-or-later for more information.

    The dialogs and texts every My OSMC module uses, in one place. They are Kodi's own
    dialogs (DialogConfirm, DialogSelect, DialogProgress, DialogNotification), so the skin
    draws them and no module needs a WindowXML of its own.

        confirm(heading, text, ...)          a question; twice= asks a second time with No
                                             focused (deleting something that cannot be undone)
        show_result(heading, msg, warnings)  a notification when all went well, an OK dialog
                                             listing the warnings when not
        Busy()                               Kodi's busy spinner around a short wait
        label(name, *details)                'name  •  detail  •  detail' for folder items
        refresh_folder(module_id)            redraw a module's folder after a change made
                                             from it, without its watcher redrawing it again
"""

import time

import xbmc
import xbmcaddon
import xbmcgui

COMMON_ID = 'script.module.osmccommon'

COLOUR_OK = 'ff7ac943'
COLOUR_WARN = 'ffe0b074'
COLOUR_ERROR = 'ffd46a6a'
COLOUR_MUTED = '66ffffff'

HOME = xbmcgui.Window(10000)

# string ids of script.module.osmccommon
YES, NO, NOT_SET, REQUIRED, KEPT = 32100, 32101, 32102, 32103, 32104
CHECK, STORE, NOT_CHECKED, CHECK_PASSED, CHECK_FAILED = 32105, 32106, 32107, 32108, 32109
FILL_IN, STORE_UNCHECKED, DISCARD_CHANGES, DISCARD, KEEP_EDITING = 32110, 32111, 32112, 32113, 32114
ERROR, STORED, WORKING, CANCEL_TO_BACKGROUND, IN_BACKGROUND = 32115, 32116, 32117, 32118, 32119
CANCEL, DONE, BROWSE, TYPE_IT_IN, CHECK_HINT, STORE_HINT = 32120, 32121, 32122, 32123, 32124, 32125
CANCELLED, TIMED_OUT = 32126, 32127

_common = None


def common_lang(string_id):
    """A string of script.module.osmccommon (the texts these helpers share)."""
    global _common
    if _common is None:
        _common = xbmcaddon.Addon(COMMON_ID)
    return _common.getLocalizedString(string_id)


def text_of(value, lang=None):
    """A string id (int) as text in lang (the module's own strings), anything else as is."""
    if isinstance(value, int):
        return (lang or common_lang)(value)
    return value or ''


def coloured(text, colour):
    return '[COLOR %s]%s[/COLOR]' % (colour, text)


def label(name, *details):
    """'name  •  detail  •  detail', the way the My OSMC folders show an item."""
    details = [detail for detail in details if detail]
    if not details:
        return name
    return '%s  [LIGHT]•  %s[/LIGHT]' % (name, '  •  '.join(details))


def row(heading, value, empty=None):
    """One heading/value pair of an item's plot (the info panel)."""
    if not value and value != 0:
        value = coloured(empty or common_lang(NOT_SET), COLOUR_MUTED)
    return '[B]%s[/B][CR]%s' % (heading, value)


def notify(heading, message, icon=None, time_ms=4000):
    xbmcgui.Dialog().notification(heading, message or '', icon or xbmcgui.NOTIFICATION_INFO, time_ms)


def show_result(heading, message, warnings=None, icon=None):
    """A notification when all is fine, an OK dialog listing the warnings when not."""
    if warnings:
        text = (message + '[CR][CR]' if message else '') + '[CR]'.join('- ' + w for w in warnings)
        xbmcgui.Dialog().ok(heading, text)
    else:
        notify(heading, message, icon)


def show_error(heading, error):
    xbmcgui.Dialog().ok(heading, str(error) or common_lang(ERROR))


def yesno_default_no(heading, text, nolabel=None, yeslabel=None):
    """Yes/no dialog with focus on No where Kodi supports it (Kodi 20+)."""
    dialog = xbmcgui.Dialog()
    nolabel = nolabel or common_lang(NO)
    yeslabel = yeslabel or common_lang(YES)
    try:
        return dialog.yesno(heading, text, nolabel=nolabel, yeslabel=yeslabel,
                            defaultbutton=xbmcgui.DLG_YESNO_NO_BTN)
    except (TypeError, AttributeError):
        return dialog.yesno(heading, text, nolabel=nolabel, yeslabel=yeslabel)


def confirm(heading, text, yeslabel=None, nolabel=None, twice=None, default_no=False):
    """Asks before doing something. twice: a second question (No focused) for what cannot
    be undone, e.g. deleting files as well. Returns True only if every answer was yes."""
    if default_no:
        if not yesno_default_no(heading, text, nolabel, yeslabel):
            return False
    elif not xbmcgui.Dialog().yesno(heading, text, nolabel=nolabel or common_lang(NO),
                                    yeslabel=yeslabel or common_lang(YES)):
        return False
    if twice:
        return bool(yesno_default_no(heading, twice, nolabel, yeslabel))
    return True


def choose(heading, options, preselect=-1):
    """options: [(label, key)]; returns the key chosen, or None."""
    if not options:
        return None
    choice = xbmcgui.Dialog().select(heading, [text for text, _ in options], preselect=preselect)
    return options[choice][1] if choice >= 0 else None


def keyboard(heading, current='', hidden=False):
    """Kodi's keyboard; the text (stripped unless hidden), or None when cancelled."""
    board = xbmc.Keyboard(current or '', heading, hidden)
    board.doModal()
    if not board.isConfirmed():
        return None
    text = board.getText()
    return text if hidden else text.strip()


class Busy(object):
    """Kodi's busy spinner while a short call runs (anything longer is a job: osmc_actions)."""

    def __enter__(self):
        xbmc.executebuiltin('ActivateWindow(busydialognocancel)')
        return self

    def __exit__(self, *exc):
        xbmc.executebuiltin('Dialog.Close(busydialognocancel)')
        return False


def refreshed_property(module_id):
    return 'MyOSMC.%s.Refreshed' % module_id


def refresh_folder(module_id):
    """Redraws the folder after a change made from it; the module's folder watcher then takes
    the new state as known instead of redrawing a second time (osmc_watcher)."""
    HOME.setProperty(refreshed_property(module_id), str(time.time()))
    xbmc.executebuiltin('Container.Refresh')
