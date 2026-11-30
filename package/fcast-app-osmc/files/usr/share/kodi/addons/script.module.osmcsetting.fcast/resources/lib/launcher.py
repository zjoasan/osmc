# -*- coding: utf-8 -*-
"""
    Stand-alone entry point, e.g. for a favourite or a keymap:
    RunScript(special://xbmc/addons/script.module.osmcsetting.fcast/resources/lib/launcher.py)
    Opens the FCast folder in My OSMC.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import xbmc

PLUGIN_URL = 'plugin://service.osmc.settings/?module=osmcfcast'

if __name__ == '__main__':
    xbmc.executebuiltin('ActivateWindow(Programs,%s,return)' % PLUGIN_URL)
