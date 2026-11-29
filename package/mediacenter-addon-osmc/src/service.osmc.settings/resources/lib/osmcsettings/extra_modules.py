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

    Packages are installed and upgraded while Kodi runs (the App Store), and both the settings
    service and the My OSMC plugin (reuselanguageinvoker) keep what they imported. So a package
    imported from another folder than the add-on's current one (a copy installed from a zip,
    replaced by the packaged add-on) or whose files were replaced since (an upgrade) is
    forgotten and imported again: see refresh_imported() and import_fresh().
"""

import importlib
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

# this interpreter's view: {package: library folder} from the last load(), and
# {package: signature of its files when it was imported}
_found = {}
_imported = {}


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
    _found.clear()
    _found.update(found)
    for package, library in found.items():
        # a folder that still holds an older copy of the package (Kodi loads the add-on from
        # library now) must not shadow it
        for entry in list(sys.path):
            if os.path.normpath(entry) != library and \
                    os.path.isfile(os.path.join(entry, package, 'osmc', 'osmc_setting.py')):
                log('Dropping %s from sys.path: %s is loaded from %s now' % (entry, package, library))
                sys.path.remove(entry)
    for library in sorted(set(found.values())):
        if library not in sys.path:
            sys.path.append(library)  # appended: never shadows a built-in module
    if found:
        log('Extra My OSMC modules: %s' % ', '.join(sorted(found)))
    return sorted(found)


def signature(folder):
    """ What changes when a package's files are replaced: dpkg writes every file anew """
    entries = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d != '__pycache__')
        for name in sorted(files):
            if not name.endswith('.py'):
                continue
            path = os.path.join(root, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            entries.append((os.path.relpath(path, folder), stat.st_ino, stat.st_mtime_ns, stat.st_size))
    return tuple(entries)


def remember(package):
    """ Notes the files an extra package was just imported from """
    library = _found.get(package)
    if library:
        _imported[package] = signature(os.path.join(library, package))


def forget(package):
    """ Drops a package and its modules from this interpreter: the next import reads the
        files that are installed now """
    for name in [name for name in sys.modules if name == package or name.startswith(package + '.')]:
        del sys.modules[name]
    _imported.pop(package, None)
    importlib.invalidate_caches()


def refresh_imported(packages=None):
    """ Forgets the extra packages (of the last load(), or the ones named) that this interpreter
        imported from another folder than Kodi's add-on folder now, or whose files changed since.
        Returns the packages forgotten. """
    stale = []
    for package in (packages if packages is not None else list(_found)):
        library = _found.get(package)
        module = sys.modules.get(package)
        if not library or module is None:
            continue
        folder = os.path.join(library, package)
        paths = [os.path.normpath(path) for path in getattr(module, '__path__', [])]
        known = _imported.get(package)
        if folder not in paths or (known is not None and known != signature(folder)):
            log('%s changed on disk, importing it again' % package)
            forget(package)
            stale.append(package)
    return stale


def import_fresh(name, package):
    """ Imports name (e.g. osmcvpn.plugin) from an extra module's package as installed now """
    load()
    refresh_imported([package])
    module = __import__(name, fromlist=[''])
    if package not in _imported:
        remember(package)
    return module
