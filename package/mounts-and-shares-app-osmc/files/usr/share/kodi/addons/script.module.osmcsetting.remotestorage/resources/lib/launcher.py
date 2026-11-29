# -*- coding: utf-8 -*-
"""
    Stand-alone entry point, e.g. for a favourite or a keymap:
    RunScript(special://xbmc/addons/script.module.osmcsetting.remotestorage/resources/lib/launcher.py)
    Opens the Mounts and Shares folder in My OSMC.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import xbmc

PLUGIN_URL = 'plugin://service.osmc.settings/?module=osmcremotestorage'

if __name__ == '__main__':
    xbmc.executebuiltin('ActivateWindow(Programs,%s,return)' % PLUGIN_URL)
