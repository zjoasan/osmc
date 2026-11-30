# -*- coding: utf-8 -*-
"""
    My OSMC entry point for the Transmission module.

    My OSMC (service.osmc.settings) finds this add-on as an extra module (its
    extra_modules.py), imports `osmctransmission.osmc.osmc_setting` and lists Transmission as
    a folder: plugin://service.osmc.settings/?module=osmctransmission, drawn by
    osmctransmission/plugin.py. The icons next to this file are what My OSMC and the skin's
    widget show.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

from osmccommon.osmc_folder import FolderSettingClass


class OSMCSettingClass(FolderSettingClass):
    ADDON_ID = 'script.module.osmcsetting.transmission'
    MODULE_ID = 'osmctransmission'
    NAME = (32000, 'Transmission')
    DESCRIPTION = (32001, "Watch, pause, add and remove torrents, and set Transmission's speed limits.")
