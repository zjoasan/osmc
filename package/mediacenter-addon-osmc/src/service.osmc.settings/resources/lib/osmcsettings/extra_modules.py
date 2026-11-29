# -*- coding: utf-8 -*-
"""
    Copyright (C) 2014-2026 OSMC (KodeKarnage)

    This file is part of service.osmc.settings

    SPDX-License-Identifier: GPL-2.0-or-later
    See LICENSES/GPL-2.0-or-later for more information.

    My OSMC modules that mediacenter-addon-osmc does not ship, for example one that
    an App Store app installs with its package.

    Such a module is an enabled add-on whose id starts with script.module.osmcsetting.
    and that is laid out like the built-in modules:

        <add-on>/addon.xml                                   xbmc.python.module, library="resources/lib/"
        <add-on>/<library>/<package>/osmc/osmc_setting.py    OSMCSettingClass
        <add-on>/<library>/<package>/osmc/F?_Icon*.png       the four icons

    service.osmc.settings cannot import such an add-on in its own addon.xml, so its
    library folder is put on sys.path here. After that <package> is a module like the
    built-in ones: a plugin folder (<package>.plugin, <package>.watcher) or a script.

    The add-on's package postinst can send 'refresh_modules' to the settings service
    (call_osmc_parent.py refresh_modules) so the module shows without a restart.
"""

import json
import os
import sys
import xml.etree.ElementTree as ElementTree

import xbmc
import xbmcvfs
from osmccommon.osmc_logging import StandardLogger

ADDON_ID = 'service.osmc.settings'
ID_PREFIX = 'script.module.osmcsetting.'

log = StandardLogger(ADDON_ID, os.path.basename(__file__)).log


def enabled_module_addons():
    """ (id, path) of the enabled script modules with an id starting with ID_PREFIX,
        at the path Kodi loads them from (a copy in ~/.kodi/addons wins, as in Kodi) """
    request = {
        'jsonrpc': '2.0',
        'id': 1,
        'method': 'Addons.GetAddons',
        'params': {'type': 'xbmc.python.module', 'enabled': True, 'properties': ['path']}
    }
    try:
        response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    except ValueError:
        return []

    addons = (response.get('result') or {}).get('addons') or []
    return [(addon['addonid'], xbmcvfs.translatePath(addon['path']))
            for addon in addons
            if addon.get('addonid', '').startswith(ID_PREFIX) and addon.get('path')]


def library_folder(addon_path):
    """ The add-on's python module folder from its addon.xml, or None """
    try:
        root = ElementTree.parse(os.path.join(addon_path, 'addon.xml')).getroot()
    except (ElementTree.ParseError, OSError) as error:
        log('Cannot read the addon.xml in %s: %s' % (addon_path, error))
        return None

    for extension in root.iter('extension'):
        if extension.get('point') == 'xbmc.python.module':
            return os.path.normpath(os.path.join(addon_path, extension.get('library') or ''))
    return None


def find(exclude=()):
    """ {package: library folder} of the extra modules that are installed and enabled.
        Packages named in exclude (the built-in modules) are left out. """
    found = {}
    for addon_id, addon_path in enabled_module_addons():
        library = library_folder(addon_path)
        if not library or not os.path.isdir(library):
            continue

        for package in sorted(os.listdir(library)):
            if not os.path.isfile(os.path.join(library, package, 'osmc', 'osmc_setting.py')):
                continue
            if package in exclude or package in found:
                log('Ignoring the module %s in %s, a module of that name is already known' %
                    (package, addon_id))
                continue
            found[package] = library

    return found


def load(exclude=()):
    """ Puts the extra modules on sys.path, returns their package names in a stable order """
    found = find(exclude)
    for library in sorted(set(found.values())):
        if library not in sys.path:
            sys.path.append(library)  # appended: never shadows a built-in module
    if found:
        log('Extra My OSMC modules: %s' % ', '.join(sorted(found)))
    return sorted(found)
