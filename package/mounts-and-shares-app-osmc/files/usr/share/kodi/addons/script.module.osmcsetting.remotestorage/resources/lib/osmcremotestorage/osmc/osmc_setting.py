# -*- coding: utf-8 -*-
"""
    My OSMC entry point for the Mounts and Shares module.

    My OSMC (service.osmc.settings) finds this add-on as an extra module (its
    extra_modules.py), imports `osmcremotestorage.osmc.osmc_setting` and lists Mounts and
    Shares as a folder: plugin://service.osmc.settings/?module=osmcremotestorage, drawn by
    osmcremotestorage/plugin.py. The icons next to this file are what My OSMC and the
    skin's widget show.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

from osmccommon.osmc_folder import FolderSettingClass


class OSMCSettingClass(FolderSettingClass):
    ADDON_ID = 'script.module.osmcsetting.remotestorage'
    MODULE_ID = 'osmcremotestorage'
    NAME = (32000, 'Mounts and Shares')
    DESCRIPTION = (32017, 'Mount SMB and NFS shares from a NAS or computer, and share folders over Samba and NFS.')
