# -*- coding: utf-8 -*-
"""
    My OSMC entry point for the VPN module.

    My OSMC (service.osmc.settings) finds this add-on as an extra module (its
    extra_modules.py), imports `osmcvpn.osmc.osmc_setting` and lists VPN as a folder:
    plugin://service.osmc.settings/?module=osmcvpn, drawn by osmcvpn/plugin.py.
    The icons next to this file are what My OSMC and the skin's widget show.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

from osmccommon.osmc_folder import FolderSettingClass


class OSMCSettingClass(FolderSettingClass):
    ADDON_ID = 'script.module.osmcsetting.vpn'
    MODULE_ID = 'osmcvpn'
    NAME = (32000, 'VPN')
    DESCRIPTION = (32012, 'Create, edit and remove OpenVPN and WireGuard profiles, and connect or disconnect them.')
