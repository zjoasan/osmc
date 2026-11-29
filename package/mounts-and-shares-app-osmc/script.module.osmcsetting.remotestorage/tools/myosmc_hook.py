#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
    Adds (or removes) the Remote Storage icon in My OSMC.

    My OSMC (service.osmc.settings) only shows modules that are
      1. imported in its addon.xml (that puts their resources/lib on sys.path), and
      2. listed in `known_modules_order` in osmc_settings_gui.py.
    This script patches both, idempotently. The import is optional="true", so My OSMC
    keeps working if the Remote Storage addon is removed.

    An OSMC update of mediacenter-addon-osmc overwrites these files; install.sh adds
    an apt hook that runs this script again after every apt/dpkg run.

    Usage (as root):  myosmc_hook.py [--remove] [--quiet]
    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
import re
import sys

ADDON_ID = 'script.module.osmcsetting.remotestorage'
MODULE = 'osmcremotestorage'
SETTINGS = '/usr/share/kodi/addons/service.osmc.settings'
ADDON_XML = os.path.join(SETTINGS, 'addon.xml')
GUI_PY = os.path.join(SETTINGS, 'resources', 'lib', 'osmcsettings', 'osmc_settings_gui.py')
IMPORT_LINE = '        <import addon="%s" version="1.0.0" optional="true"/>\n' % ADDON_ID

QUIET = '--quiet' in sys.argv


def say(message):
    if not QUIET:
        print(message)


def read(path):
    with open(path, 'r', encoding='utf-8') as handle:
        return handle.read()


def write(path, content):
    tmp = path + '.remotestorage-tmp'
    with open(tmp, 'w', encoding='utf-8') as handle:
        handle.write(content)
    os.chmod(tmp, os.stat(path).st_mode & 0o7777)
    os.replace(tmp, path)


def patch_addon_xml(remove):
    text = read(ADDON_XML)
    present = ADDON_ID in text
    if remove:
        if not present:
            return False
        text = re.sub(r'[ \t]*<import addon="%s"[^>]*/>\n?' % re.escape(ADDON_ID), '', text)
    else:
        if present:
            return False
        if '</requires>' not in text:
            raise RuntimeError('no </requires> in %s' % ADDON_XML)
        text = text.replace('    </requires>', IMPORT_LINE + '    </requires>', 1) \
            if '    </requires>' in text else text.replace('</requires>', IMPORT_LINE + '</requires>', 1)
    write(ADDON_XML, text)
    return True


def patch_gui(remove):
    text = read(GUI_PY)
    match = re.search(r'(self\.known_modules_order = \{)(.*?)(\n(\s*)\})', text, re.S)
    if not match:
        raise RuntimeError('known_modules_order not found in %s - My OSMC changed?' % GUI_PY)
    body = match.group(2)
    present = ('"%s"' % MODULE) in body
    if remove:
        if not present:
            return False
        body = re.sub(r'\n\s*"%s":\s*\d+,?' % MODULE, '', body)
    else:
        if present:
            return False
        orders = [int(n) for n in re.findall(r':\s*(\d+)', body)]
        indent = re.search(r'\n(\s*)"', body).group(1) if re.search(r'\n(\s*)"', body) else ' ' * 12
        if body.rstrip() and not body.rstrip().endswith(','):
            body = body.rstrip() + ','
        body = body.rstrip() + '\n%s"%s": %d,' % (indent, MODULE, (max(orders) + 1) if orders else 99)
    text = text[:match.start(2)] + body + text[match.end(2):]
    write(GUI_PY, text)
    return True


def main():
    remove = '--remove' in sys.argv
    if os.geteuid() != 0:
        print('Run as root (sudo).')
        return 1
    if not (os.path.exists(ADDON_XML) and os.path.exists(GUI_PY)):
        say('My OSMC (service.osmc.settings) not found - nothing to do.')
        return 0
    changed_xml = patch_addon_xml(remove)
    changed_gui = patch_gui(remove)
    if changed_xml or changed_gui:
        say('My OSMC %s. Restart Kodi to apply: sudo systemctl restart mediacenter'
            % ('restored' if remove else 'patched'))
    else:
        say('My OSMC already %s.' % ('clean' if remove else 'patched'))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:  # never break apt
        print('remotestorage myosmc hook: %s' % error)
        sys.exit(0 if QUIET else 1)
