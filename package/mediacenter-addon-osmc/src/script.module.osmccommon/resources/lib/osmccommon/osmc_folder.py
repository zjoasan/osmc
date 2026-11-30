# -*- coding: utf-8 -*-
"""
    Copyright (C) 2014-2026 OSMC

    This file is part of script.module.osmccommon

    SPDX-License-Identifier: GPL-2.0-or-later
    See LICENSES/GPL-2.0-or-later for more information.

    What every My OSMC folder module has in common: plugin://service.osmc.settings/?module=<id>

        FolderPlugin        <module>/plugin.py: urls, list items, the end of the folder, a call
                            to the backend that shows what went wrong, actions as a menu and as
                            the context menu, redrawing, and a guard that says what failed
                            instead of leaving an empty folder
        FolderSettingClass  <module>/osmc/osmc_setting.py: how My OSMC lists the module

    A module then only says what its folder shows and what its actions do:

        class MyAppPlugin(FolderPlugin):
            ADDON_ID = 'script.module.osmcsetting.myapp'
            MODULE_ID = 'osmcmyapp'

            def run(self):
                ...

        def run(handle, params):
            MyAppPlugin.entry(handle, params)
"""

import os
import traceback
from urllib.parse import urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin

from . import osmc_actions, osmc_setting, osmc_ui

BASE_URL = 'plugin://service.osmc.settings/'


def module_url(module_id, **params):
    query = dict(module=module_id)
    query.update((key, value) for key, value in params.items() if value is not None)
    return '%s?%s' % (BASE_URL, urlencode(query))


def open_folder(module_id):
    """Shows a module's folder, e.g. from a favourite, a keymap or the skin's widget."""
    xbmc.executebuiltin('ActivateWindow(Programs,%s,return)' % module_url(module_id))


class FolderPlugin(object):
    """Base of a module's plugin folder. Subclasses set ADDON_ID and MODULE_ID (and ICON) and
    implement run(); start it with entry(handle, params)."""

    ADDON_ID = None
    MODULE_ID = None
    ICON = None              # default art for items; None: the module's FO_Icon.png
    ERROR_HEADING = None     # string id of the module for "something went wrong" dialogs

    def __init__(self, handle, params):
        self.handle = handle
        self.params = params
        self.dialog = xbmcgui.Dialog()
        self.addon = xbmcaddon.Addon(self.ADDON_ID)

    # ---- texts and urls -------------------------------------------------------------------

    def lang(self, string_id):
        return self.addon.getLocalizedString(string_id)

    def text(self, value):
        return osmc_ui.text_of(value, self.lang)

    def url(self, **params):
        return module_url(self.MODULE_ID, **params)

    @property
    def name(self):
        return self.addon.getAddonInfo('name')

    @property
    def error_heading(self):
        return self.lang(self.ERROR_HEADING) if self.ERROR_HEADING else self.name

    def icon(self):
        if self.ICON:
            return self.ICON
        module = __import__(type(self).__module__, fromlist=[''])
        return os.path.join(os.path.dirname(os.path.abspath(module.__file__)), 'osmc', 'FO_Icon.png')

    # ---- list items ----------------------------------------------------------------------

    def list_item(self, text, second='', plot='', icon=None, selected=False, properties=None, context=None):
        item = xbmcgui.ListItem(text, second, offscreen=True)
        art = icon or self.icon()
        item.setArt({'icon': art, 'thumb': art})
        if plot:
            item.getVideoInfoTag().setPlot(plot)
            item.setProperty('description', plot)
        for key, value in (properties or {}).items():
            item.setProperty(key, str(value))  # for skins: ListItem.Property(<key>)
        if selected:
            item.select(True)  # skins draw it in their selected colour
        if context:
            item.addContextMenuItems(context)
        return item

    def entry_item(self, text, params, folder=False, **item_args):
        """(url, list item, is folder) for addDirectoryItems."""
        return self.url(**params), self.list_item(text, **item_args), folder

    def end_directory(self, items, category=None):
        """Ends the folder; items None: it could not be drawn (the reason was shown)."""
        if self.handle < 0:
            return
        if items is None:
            xbmcplugin.endOfDirectory(self.handle, succeeded=False)
            return
        xbmcplugin.setPluginCategory(self.handle, category or self.name)
        xbmcplugin.addDirectoryItems(self.handle, items, len(items))
        xbmcplugin.endOfDirectory(self.handle, succeeded=True, cacheToDisc=False)

    # ---- actions -------------------------------------------------------------------------

    def call(self, group, action, payload=None, timeout=None, busy=False, quiet_codes=()):
        """The backend's reply, or None after showing what went wrong. An error whose code is
        in quiet_codes is raised instead, for the caller to handle."""
        try:
            if busy:
                with osmc_ui.Busy():
                    return osmc_actions.call(group, action, payload, timeout)
            return osmc_actions.call(group, action, payload, timeout)
        except osmc_actions.ActionError as error:
            if error.code in quiet_codes:
                raise
            osmc_ui.show_error(self.error_heading, error)
            return None

    def choose(self, heading, actions):
        """actions: [(label, key)] as a select dialog; the key chosen, or None."""
        return osmc_ui.choose(heading, actions)

    def context_menu(self, actions, **target):
        """actions: [(label, key)] as context menu entries running ?action=<key>&<target>."""
        return [(text, 'RunPlugin(%s)' % self.url(action=key, **target)) for text, key in actions]

    def refresh(self):
        osmc_ui.refresh_folder(self.MODULE_ID)

    # ---- running -------------------------------------------------------------------------

    def run(self):
        raise NotImplementedError

    @classmethod
    def entry(cls, handle, params):
        """Runs the folder; an unexpected error is shown (and logged) instead of an empty folder."""
        try:
            cls(handle, params).run()
        except Exception as error:
            xbmc.log('[%s] %s' % (cls.ADDON_ID, traceback.format_exc()), xbmc.LOGERROR)
            try:
                name = xbmcaddon.Addon(cls.ADDON_ID).getAddonInfo('name')
            except Exception:
                name = cls.ADDON_ID
            xbmcgui.Dialog().ok(name, '%s:[CR]%s' % (osmc_ui.common_lang(osmc_ui.ERROR), error))
            if handle >= 0:  # a folder Kodi is waiting for
                xbmcplugin.endOfDirectory(handle, succeeded=False)


class FolderSettingClass(osmc_setting.OSMCSettingClass):
    """How My OSMC lists a folder module. Subclass it in <module>/osmc/osmc_setting.py (the
    icons are found next to the file the subclass is in):

        class OSMCSettingClass(FolderSettingClass):
            ADDON_ID = 'script.module.osmcsetting.myapp'
            MODULE_ID = 'osmcmyapp'
            NAME = (32000, 'My App')
            DESCRIPTION = (32001, 'What the app does, in one sentence.')
    """

    ADDON_ID = None
    MODULE_ID = None
    NAME = (None, '')         # (string id of the module, text if the string is missing)
    DESCRIPTION = (None, '')

    def __init__(self):
        super(FolderSettingClass, self).__init__()
        self.addon_id = self.ADDON_ID
        self.short_name = self._text(self.NAME)
        self.short_name_i18n = None
        self.description = self._text(self.DESCRIPTION)
        self.description_i18n = None
        self.setting_data_method = {}
        self.reboot_required = False
        self.plugin_folder = True  # My OSMC lists the module as a folder: <module>.plugin

    def _text(self, pair):
        string_id, default = pair
        return (self.me.getLocalizedString(string_id) if string_id else '') or default

    def run(self):
        # opened from elsewhere, e.g. the skin's My OSMC widget: show the folder
        open_folder(self.MODULE_ID)
