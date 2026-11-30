# -*- coding: utf-8 -*-
"""
    My OSMC entry point for the FCast module: listed as a folder,
    plugin://service.osmc.settings/?module=osmcfcast, drawn by osmcfcast/plugin.py.
    The icons next to this file are what My OSMC and the skin's widget show.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

from osmccommon.osmc_folder import FolderSettingClass


class OSMCSettingClass(FolderSettingClass):
    ADDON_ID = 'script.module.osmcsetting.fcast'
    MODULE_ID = 'osmcfcast'
    NAME = (32000, 'FCast')
    DESCRIPTION = (32001, 'Cast videos, music and pictures from your phone to this device.')
