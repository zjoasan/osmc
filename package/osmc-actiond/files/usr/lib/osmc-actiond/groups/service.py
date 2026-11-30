# -*- coding: utf-8 -*-
"""
    Built-in action group "service": start, stop and look at the systemd units of the apps.

    Only units that a group lists under "units" in its groups.d file can be controlled
    (an app's groups.d/myapp.json lists myapp.service), so this is not a general systemctl.
    A start or stop marks the owning group changed as well, so its folder in Kodi redraws.

        status   {"unit": U}                 -> active, state, sub, enabled, description
        start    {"unit": U}                 (async: a unit may take a while, e.g. a sleep)
        stop     {"unit": U}
        restart  {"unit": U}
        enable   {"unit": U, "now": bool}    start (or stop) as well with "now"
        disable  {"unit": U, "now": bool}

    SPDX-License-Identifier: GPL-2.0-or-later
"""

ACTION_OPTIONS = {
    'status': {'timeout': 20},
    'start': {'timeout': 180, 'async': True, 'lock': True, 'title': 'Start'},
    'stop': {'timeout': 120, 'async': True, 'lock': True, 'title': 'Stop'},
    'restart': {'timeout': 240, 'async': True, 'lock': True, 'title': 'Restart'},
    'enable': {'timeout': 180, 'lock': True, 'title': 'Enable'},
    'disable': {'timeout': 120, 'lock': True, 'title': 'Disable'},
}

PROPERTIES = ('LoadState', 'ActiveState', 'SubState', 'UnitFileState', 'Description')
ENABLED = ('enabled', 'enabled-runtime', 'static', 'alias', 'indirect', 'generated')


def unit_of(payload, ctx):
    """The unit asked for and the group that lists it; refuses any other unit."""
    unit = payload.get('unit')
    units = ctx.units()
    if not isinstance(unit, str) or unit not in units:
        raise ActionError('No app lets osmc-actiond control the unit "%s"' % unit, code='invalid')
    return unit, units[unit]


def show(ctx, unit):
    rc, out, err = ctx.run(['systemctl', 'show', '--no-pager', '-p', ','.join(PROPERTIES), unit], timeout=15)
    values = {}
    for line in out.splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            values[key] = value
    if rc != 0 or not values:
        raise ActionError('systemctl could not show %s: %s' % (unit, (err or '').strip() or rc))
    active = values.get('ActiveState', '')
    return {'unit': unit, 'loaded': values.get('LoadState') == 'loaded', 'active': active == 'active',
            'state': active, 'sub': values.get('SubState', ''),
            'enabled': values.get('UnitFileState', '') in ENABLED,
            'description': values.get('Description') or unit}


def journal_tail(ctx, unit, lines=6):
    rc, out, err = ctx.run(['journalctl', '-u', unit, '-n', str(lines), '-o', 'cat', '--no-pager'], timeout=15)
    return [line for line in out.splitlines() if line.strip()][-lines:]


def change(ctx, payload, verb, done_text):
    unit, owner = unit_of(payload, ctx)
    before = show(ctx, unit)
    ctx.progress(None, '%s %s' % (verb.capitalize(), before['description']))
    rc, out, err = ctx.run(['systemctl', verb, unit], timeout=170)
    after = show(ctx, unit)
    ctx.mark_changed(owner)
    if rc != 0:
        tail = journal_tail(ctx, unit)
        reason = (err or '').strip().splitlines()[-1:] or ['systemctl %s failed (%s)' % (verb, rc)]
        raise ActionError('%s: %s' % (after['description'], reason[0]), code='failed',
                          status=after, journal=tail)
    after['message'] = '%s %s.' % (after['description'], done_text)
    return after


def status(payload, ctx):
    unit, _ = unit_of(payload, ctx)
    return show(ctx, unit)


def start(payload, ctx):
    return change(ctx, payload, 'start', 'started')


def stop(payload, ctx):
    return change(ctx, payload, 'stop', 'stopped')


def restart(payload, ctx):
    return change(ctx, payload, 'restart', 'restarted')


def set_enabled(payload, ctx, verb):
    unit, owner = unit_of(payload, ctx)
    cmd = ['systemctl', verb] + (['--now'] if payload.get('now') else []) + [unit]
    rc, out, err = ctx.run(cmd, timeout=170)
    after = show(ctx, unit)
    ctx.mark_changed(owner)
    if rc != 0:
        raise ActionError('%s: %s' % (after['description'], (err or '').strip() or rc), status=after)
    after['message'] = '%s %sd.' % (after['description'], verb)
    return after


def enable(payload, ctx):
    return set_enabled(payload, ctx, 'enable')


def disable(payload, ctx):
    return set_enabled(payload, ctx, 'disable')


ACTIONS = {'status': status, 'start': start, 'stop': stop, 'restart': restart,
           'enable': enable, 'disable': disable}
