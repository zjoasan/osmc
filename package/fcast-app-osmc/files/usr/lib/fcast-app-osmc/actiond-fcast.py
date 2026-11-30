# -*- coding: utf-8 -*-
"""
    osmc-actiond group "fcast" (fcast-app-osmc): turns the FCast receiver on and off for
    My OSMC > FCast, declared in /usr/lib/osmc-actiond/groups.d/fcast.json.

    On and off are two things that belong together:
      - the Kodi service add-on service.fcast.receiver, enabled or disabled through
        osmc-addon-ctl (which starts or stops it inside the running Kodi), and
      - the mDNS announcement /etc/avahi/services/fcast-osmc.service (root), so phones
        only see this device while it can actually receive.

        status    -> enabled, queued, published, listening, port
        enable    -> the same, after turning it on
        disable   -> the same, after turning it off

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
import shutil
import socket
import tempfile
import time

ADDON_ID = 'service.fcast.receiver'
CTL = os.environ.get('OSMC_ADDON_CTL', '/usr/bin/osmc-addon-ctl')
AVAHI_SRC = os.environ.get('FCAST_AVAHI_SRC', '/usr/share/fcast-app-osmc/avahi/fcast-osmc.service')
AVAHI_DST = os.environ.get('FCAST_AVAHI_DST', '/etc/avahi/services/fcast-osmc.service')
PORT = int(os.environ.get('FCAST_PORT', '46899'))
EXIT_OK, EXIT_NO, EXIT_NODB, EXIT_ERR, EXIT_QUEUED = 0, 1, 2, 3, 4
LISTEN_WAIT = 4  # seconds to wait for the receiver to listen after turning it on

ACTION_OPTIONS = {
    'status': {'timeout': 40},
    'enable': {'timeout': 90, 'lock': True, 'title': 'Turn FCast on'},
    'disable': {'timeout': 90, 'lock': True, 'title': 'Turn FCast off'},
}

try:
    ActionError  # osmc-actiond puts it into the module before loading it
except NameError:
    class ActionError(Exception):
        def __init__(self, message, code='failed', **extra):
            super(ActionError, self).__init__(message)
            self.code = code
            self.extra = extra


def last_line(text):
    lines = [line.strip() for line in (text or '').splitlines() if line.strip()]
    return lines[-1] if lines else ''


def listening(port=PORT, timeout=0.5):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=timeout):
            return True
    except OSError:
        return False


def require_ctl():
    if not os.access(CTL, os.X_OK):
        raise ActionError('osmc-addon-ctl is not installed. Install it with: sudo apt install osmc-addon-ctl',
                          code='unavailable')


def addon_state(ctx):
    require_ctl()
    rc, out, err = ctx.run([CTL, 'status', ADDON_ID], timeout=35)
    if rc not in (EXIT_OK, EXIT_NO, EXIT_NODB):
        raise ActionError(last_line(err) or last_line(out) or 'osmc-addon-ctl failed (%s)' % rc)
    return rc == EXIT_OK


def set_addon(ctx, enabled):
    require_ctl()
    rc, out, err = ctx.run([CTL, 'enable' if enabled else 'disable', ADDON_ID], timeout=80)
    if rc not in (EXIT_OK, EXIT_QUEUED):
        raise ActionError(last_line(err) or last_line(out) or 'osmc-addon-ctl failed (%s)' % rc)
    return rc == EXIT_QUEUED


def publish(ctx, on):
    """Writes or removes the avahi service file; avahi-daemon notices either way."""
    if on:
        folder = os.path.dirname(AVAHI_DST)
        if not os.path.isdir(folder):
            return False  # no avahi here: senders have to connect by address
        fd, tmp = tempfile.mkstemp(dir=folder, prefix='.fcast-')
        os.close(fd)
        shutil.copyfile(AVAHI_SRC, tmp)
        os.chmod(tmp, 0o644)
        os.replace(tmp, AVAHI_DST)
    else:
        try:
            os.remove(AVAHI_DST)
        except FileNotFoundError:
            return False
    ctx.run(['systemctl', 'reload', 'avahi-daemon.service'], timeout=20)
    return True


def status(payload, ctx, queued=False):
    return {'enabled': addon_state(ctx), 'queued': queued, 'published': os.path.exists(AVAHI_DST),
            'avahi': os.path.isdir(os.path.dirname(AVAHI_DST)), 'listening': listening(), 'port': PORT}


def enable(payload, ctx):
    queued = set_addon(ctx, True)
    publish(ctx, True)
    deadline = time.time() + (0 if queued else LISTEN_WAIT)
    while not listening() and time.time() < deadline and not ctx.cancelled():
        time.sleep(0.25)
    reply = status(payload, ctx, queued)
    if queued:
        reply['message'] = 'FCast turns on when Kodi has started.'
    elif reply['listening']:
        reply['message'] = 'FCast is on: phones on this network can cast to this device.'
    else:
        reply['message'] = 'FCast is on, but not listening on port %d yet.' % PORT
    return reply


def disable(payload, ctx):
    queued = set_addon(ctx, False)
    publish(ctx, False)
    reply = status(payload, ctx, queued)
    reply['message'] = 'FCast is off.'
    return reply


ACTIONS = {'status': status, 'enable': enable, 'disable': disable}
