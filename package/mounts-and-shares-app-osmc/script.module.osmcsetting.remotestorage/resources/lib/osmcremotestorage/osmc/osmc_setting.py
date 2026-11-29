# -*- coding: utf-8 -*-
"""
    My OSMC entry point for the Remote Storage module.

    My OSMC (service.osmc.settings) imports `<package>.osmc.osmc_setting`, creates
    OSMCSettingClass and calls run() / start() when the icon is clicked. The icons
    next to this file (FX_Icon.png, FO_Icon.png and the *_Widget variants) are what
    My OSMC shows for the module.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

from osmccommon import osmc_setting

ADDON_ID = 'script.module.osmcsetting.remotestorage'


class OSMCSettingClass(osmc_setting.OSMCSettingClass):

    def __init__(self):
        super(OSMCSettingClass, self).__init__()

        self.addon_id = ADDON_ID

        self.short_name = self.me.getLocalizedString(32000) or 'Remote Storage'
        self.short_name_i18n = None

        self.description = self.me.getLocalizedString(32017) or \
            'Manage SMB and NFS network mounts, and share folders over Samba and NFS.'
        self.description_i18n = None

        self.setting_data_method = {'none': {'setting_value': ''}}

        self.reboot_required = False

    def run(self):
        from ..gui import open_main_window
        open_main_window()
