# -*- coding: utf-8 -*-
"""
    Stand-alone entry point, for use without My OSMC, e.g. from a menu item:
    RunScript(special://home/addons/script.module.osmcsetting.remotestorage/resources/lib/launcher.py)

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from osmcremotestorage.gui import open_main_window  # noqa: E402

if __name__ == '__main__':
    open_main_window()
