# -*- coding: utf-8 -*-
"""
    How speeds, sizes, times and torrent states read in the Transmission folder.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

# the string id of each torrent state the backend reports
STATES = {'downloading': 32056, 'seeding': 32057, 'paused': 32058, 'finished': 32059,
          'queued': 32060, 'checking': 32061, 'metadata': 32062, 'error': 32055}
UNKNOWN_STATE = 32063
ACTIVE_STATES = ('downloading', 'seeding', 'metadata', 'checking')

# what the folder counts in "All torrents", in this order
COUNTED = (('downloading', 32016), ('seeding', 32017), ('queued', 32019), ('paused', 32018),
           ('error', 32020))


def _scaled(value, base, units):
    value = float(value or 0)
    for unit in units[:-1]:
        if abs(value) < base:
            return value, unit
        value /= base
    return value, units[-1]


def speed(bytes_per_second, base=1000):
    """'0 kB/s', '850 kB/s', '1.2 MB/s' (Transmission counts in units of 1000 by default)."""
    value = float(bytes_per_second or 0) / base
    value, unit = _scaled(value, base, ('kB/s', 'MB/s', 'GB/s'))
    return ('%.1f %s' if unit != 'kB/s' and value < 100 else '%.0f %s') % (value, unit)


def limit(kilobytes_per_second, enabled, no_limit):
    if not enabled:
        return no_limit
    return speed((kilobytes_per_second or 0) * 1000)


def size(count, base=1000):
    value, unit = _scaled(count, base, ('B', 'kB', 'MB', 'GB', 'TB'))
    return ('%.0f %s' if unit in ('B', 'kB') or value >= 100 else '%.1f %s') % (value, unit)


def duration(seconds):
    """'45 s', '12 min', '3 h 20 min', '2 d 4 h'; None for unknown."""
    if seconds is None or seconds < 0:
        return None
    seconds = int(seconds)
    if seconds < 60:
        return '%d s' % seconds
    minutes = seconds // 60
    if minutes < 60:
        return '%d min' % minutes
    hours, minutes = divmod(minutes, 60)
    if hours < 24:
        return '%d h %d min' % (hours, minutes) if minutes else '%d h' % hours
    days, hours = divmod(hours, 24)
    return '%d d %d h' % (days, hours) if hours else '%d d' % days


def ratio(value):
    if value == 'inf':
        return '∞'
    if value is None:
        return None
    return '%.2f' % value


def percent(value):
    value = float(value or 0)
    if value >= 100:
        return '100%'
    return '%.1f%%' % value if value < 10 and value % 1 else '%d%%' % int(value)
