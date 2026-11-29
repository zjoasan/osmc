# -*- coding: utf-8 -*-
"""
    My OSMC entry point for the VPN module.

    My OSMC (service.osmc.settings) finds this add-on as an extra module (its
    extra_modules.py), imports `osmcvpn.osmc.osmc_setting` and lists VPN as a folder:
    plugin://service.osmc.settings/?module=osmcvpn, drawn by osmcvpn/plugin.py.
    The icons next to this file are what My OSMC and the skin's widget show.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import xbmc
from osmccommon import osmc_setting

ADDON_ID = 'script.module.osmcsetting.vpn'
PLUGIN_URL = 'plugin://service.osmc.settings/?module=osmcvpn'


class OSMCSettingClass(osmc_setting.OSMCSettingClass):

    def __init__(self):
        super(OSMCSettingClass, self).__init__()

        self.addon_id = ADDON_ID

        self.short_name = self.me.getLocalizedString(32000) or 'VPN'
        self.short_name_i18n = None

        self.description = self.me.getLocalizedString(32012) or \
            'Create, edit and remove OpenVPN and WireGuard profiles, and connect or disconnect them.'
        self.description_i18n = None

        self.setting_data_method = {}

        self.reboot_required = False

        # My OSMC lists VPN as a folder, see osmcvpn/plugin.py
        self.plugin_folder = True

    def run(self):
        # opened from elsewhere, e.g. the skin's My OSMC widget: show the folder
        xbmc.executebuiltin('ActivateWindow(Programs,%s,return)' % PLUGIN_URL)
