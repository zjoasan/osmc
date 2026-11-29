import os
import sys

import xbmcaddon
import xbmcvfs

ADDON = xbmcaddon.Addon()
sys.path.insert(0, os.path.join(xbmcvfs.translatePath(ADDON.getAddonInfo("path")), "resources", "lib"))

from fcastkodi.service import run  # noqa: E402

run(ADDON)
