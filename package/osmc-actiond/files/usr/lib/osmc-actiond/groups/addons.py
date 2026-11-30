# -*- coding: utf-8 -*-
"""
    Built-in action group "addons": osmc-addon-ctl, with structured replies.

    osmc-addon-ctl stays the one place that knows how to reach Kodi's add-on database
    (online through service.osmc.addonctl, offline in Addons<N>.db, or queued); this group
    only gives it a JSON face, so a GUI can enable, disable or update an app's add-ons
    without its own sudo rule. Installing from zip files and deleting files stay on the
    command line on purpose.

        status    {"id": ID}   -> enabled, registered, message
        list      {"enabled": true|false (optional)} -> items [{id, enabled, version}]
        enable    {"id": ID}
        disable   {"id": ID}
        register  {"id": ID, "enable": bool}
        update    {"id": ID}
        remove    {"id": ID}   (unregister; the files stay)

    A request Kodi cannot take yet is queued by osmc-addon-ctl (its exit code 4): the reply
    is then ok with "queued": true.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
import re

CTL = os.environ.get('OSMC_ADDON_CTL', '/usr/bin/osmc-addon-ctl')
RE_ID = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$')
EXIT_OK, EXIT_NO, EXIT_NODB, EXIT_ERR, EXIT_QUEUED = 0, 1, 2, 3, 4

ACTION_OPTIONS = {
    'status': {'timeout': 40},
    'list': {'timeout': 60},
    'enable': {'timeout': 120, 'lock': True, 'title': 'Enable add-on'},
    'disable': {'timeout': 120, 'lock': True, 'title': 'Disable add-on'},
    'register': {'timeout': 120, 'lock': True, 'title': 'Register add-on'},
    'update': {'timeout': 180, 'lock': True, 'title': 'Update add-on'},
    'remove': {'timeout': 120, 'lock': True, 'title': 'Remove add-on'},
}


def last_line(text):
    lines = [line.strip() for line in (text or '').splitlines() if line.strip()]
    return lines[-1] if lines else ''


def addon_id(payload):
    value = payload.get('id')
    if not isinstance(value, str) or not RE_ID.match(value) or value in ('.', '..'):
        raise ActionError('Invalid add-on id "%s"' % value, code='invalid')
    return value


def ctl(ctx, args, timeout):
    if not os.access(CTL, os.X_OK):
        raise ActionError('osmc-addon-ctl is not installed', code='unavailable')
    rc, out, err = ctx.run([CTL] + args, timeout=timeout)
    return rc, out, err, last_line(out) or last_line(err)


def status(payload, ctx):
    aid = addon_id(payload)
    rc, out, err, message = ctl(ctx, ['status', aid], 35)
    if rc in (EXIT_OK, EXIT_NO, EXIT_NODB):
        return {'id': aid, 'enabled': rc == EXIT_OK,
                'registered': rc == EXIT_OK or 'not registered' not in message,
                'message': message}
    raise ActionError(message or 'osmc-addon-ctl failed (%s)' % rc)


def list_addons(payload, ctx):
    args = ['list']
    if payload.get('enabled') is True:
        args.append('--enabled')
    elif payload.get('enabled') is False:
        args.append('--disabled')
    rc, out, err, message = ctl(ctx, args, 55)
    if rc not in (EXIT_OK, EXIT_NO):
        raise ActionError(last_line(err) or 'osmc-addon-ctl failed (%s)' % rc)
    items = []
    for line in out.splitlines():
        parts = line.split('\t')
        if len(parts) >= 2 and RE_ID.match(parts[0]):
            items.append({'id': parts[0], 'enabled': parts[1] == 'enabled',
                          'version': parts[2] if len(parts) > 2 else ''})
    return {'items': items}


def change(payload, ctx, args, done):
    aid = addon_id(payload)
    rc, out, err, message = ctl(ctx, args + [aid], 115)
    if rc == EXIT_OK:
        return {'id': aid, 'queued': False, 'message': message or '%s %s.' % (aid, done)}
    if rc == EXIT_QUEUED:
        return {'id': aid, 'queued': True, 'message': message or '%s: queued until Kodi runs.' % aid}
    raise ActionError(message or 'osmc-addon-ctl failed (%s)' % rc,
                      code={EXIT_NO: 'not_found', EXIT_NODB: 'unavailable'}.get(rc, 'failed'))


def enable(payload, ctx):
    return change(payload, ctx, ['enable'], 'enabled')


def disable(payload, ctx):
    return change(payload, ctx, ['disable'], 'disabled')


def register(payload, ctx):
    return change(payload, ctx, ['register'] + (['--enable'] if payload.get('enable') else []), 'registered')


def update(payload, ctx):
    return change(payload, ctx, ['update'], 'updated')


def remove(payload, ctx):
    return change(payload, ctx, ['remove'], 'removed')


ACTIONS = {'status': status, 'list': list_addons, 'enable': enable, 'disable': disable,
           'register': register, 'update': update, 'remove': remove}
