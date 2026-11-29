# -*- coding: utf-8 -*-
"""
    Bridge between the Kodi GUI (runs as the osmc user) and the privileged helper.

    The helper is run with `sudo -n`, which works out of the box on OSMC because
    the osmc user has passwordless sudo. Requests and replies are JSON.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import json
import os
import subprocess

import xbmc
import xbmcaddon
import xbmcvfs

ADDON_ID = 'script.module.osmcsetting.remotestorage'
PYTHON = '/usr/bin/python3' if os.path.exists('/usr/bin/python3') else 'python3'


class HelperError(Exception):
    """Raised with a message that can be shown to the user."""


def log(message, level=xbmc.LOGDEBUG):
    xbmc.log('[%s] %s' % (ADDON_ID, message), level)


def helper_path():
    addon_path = xbmcvfs.translatePath(xbmcaddon.Addon(ADDON_ID).getAddonInfo('path'))
    return os.path.join(addon_path, 'resources', 'bin', 'remotestorage_helper.py')


def call(action, payload=None, timeout=120):
    """Run one helper action and return its reply dict, or raise HelperError."""
    cmd = ['sudo', '-n', PYTHON, helper_path(), action]
    env = dict((k, v) for k, v in os.environ.items() if k not in ('PYTHONHOME', 'PYTHONPATH'))
    log('helper %s' % action)
    try:
        proc = subprocess.run(cmd, input=json.dumps(payload or {}), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True,
                              timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        raise HelperError('The operation timed out after %d seconds.' % timeout)
    except OSError as error:
        raise HelperError('Could not start the helper: %s' % error)

    try:
        reply = json.loads(proc.stdout)
    except ValueError:
        err = (proc.stderr or '').strip()
        if 'password is required' in err:
            raise HelperError('sudo asked for a password. The osmc user needs passwordless sudo.')
        log('helper failed rc=%s stderr=%s' % (proc.returncode, err), xbmc.LOGERROR)
        raise HelperError(err.splitlines()[-1] if err else 'Helper failed (code %s).' % proc.returncode)

    if not reply.get('ok'):
        if reply.get('trace'):
            log(reply['trace'], xbmc.LOGERROR)
        raise HelperError(reply.get('error') or 'Unknown error')
    return reply
