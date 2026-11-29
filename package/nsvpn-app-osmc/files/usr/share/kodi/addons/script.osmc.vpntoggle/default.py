# -*- coding: utf-8 -*-
"""
    VPN on/off: see osmcvpn/toggle.py in script.module.osmcsetting.vpn.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import xbmcaddon

from osmcvpn import toggle

if __name__ == '__main__':
    toggle.run(ask=xbmcaddon.Addon().getSettingBool('ask'))
