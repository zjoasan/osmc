# -*- coding: utf-8 -*-
"""
    Bridge between the Kodi GUI (runs as the osmc user) and the privileged helper.

    The helper is installed by the mounts-and-shares-app-osmc package, together with this
    module, as /usr/lib/mounts-and-shares/remotestorage-helper (root-owned) and run with
    `sudo -n`; /etc/sudoers.d/mounts-and-shares allows exactly that.
    Requests and replies are JSON.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import json
import os
import subprocess

import xbmc

ADDON_ID = 'script.module.osmcsetting.remotestorage'
HELPER = '/usr/lib/mounts-and-shares/remotestorage-helper'
SYSTEM_PACKAGE = 'mounts-and-shares-app-osmc'


class HelperError(Exception):
    """Raised with a message that can be shown to the user."""


class NotInstalled(HelperError):
    """The system package with the helper is missing."""


def log(message, level=xbmc.LOGDEBUG):
    xbmc.log('[%s] %s' % (ADDON_ID, message), level)


def installed():
    return os.access(HELPER, os.X_OK)


def call(action, payload=None, timeout=120):
    """Run one helper action and return its reply dict, or raise HelperError."""
    if not installed():
        raise NotInstalled('Mounts and Shares is not installed completely. Reinstall it from '
                           'My OSMC > App Store, or with: sudo apt install --reinstall %s'
                           % SYSTEM_PACKAGE)
    cmd = ['sudo', '-n', HELPER, action]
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
            raise HelperError('sudo asked for a password: /etc/sudoers.d/mounts-and-shares is '
                              'missing. Reinstall with: sudo apt install --reinstall %s'
                              % SYSTEM_PACKAGE)
        log('helper failed rc=%s stderr=%s' % (proc.returncode, err), xbmc.LOGERROR)
        raise HelperError(err.splitlines()[-1] if err else 'Helper failed (code %s).' % proc.returncode)

    if not reply.get('ok'):
        if reply.get('trace'):
            log(reply['trace'], xbmc.LOGERROR)
        raise HelperError(reply.get('error') or 'Unknown error')
    return reply
