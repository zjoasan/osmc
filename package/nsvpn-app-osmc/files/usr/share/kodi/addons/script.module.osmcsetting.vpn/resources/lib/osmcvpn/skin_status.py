# -*- coding: utf-8 -*-
"""
    The VPN state as Home window properties, for skins. Run by the service part of
    script.osmc.vpntoggle; reads /run/osmc-vpn/status.json, which nsvpn-monitor keeps
    current, so it needs no root:

        Window(Home).Property(OSMCVPN.Connected)  true while a VPN is connected, else empty
        Window(Home).Property(OSMCVPN.State)      connected, connecting, waiting or empty
        Window(Home).Property(OSMCVPN.Profile)    the profile or namespace that is up
        Window(Home).Property(OSMCVPN.Type)       openvpn, wireguard or namespace

    Notifications about the VPN come from nsvpn-monitor through osmc-notify.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import json

import xbmc

from .common import HOME

STATUS_FILE = '/run/osmc-vpn/status.json'
INTERVAL = 5
PROPERTIES = ('Connected', 'State', 'Profile', 'Type')


def read_active():
    try:
        with open(STATUS_FILE, encoding='utf-8') as handle:
            return json.load(handle).get('active') or {}
    except (OSError, ValueError, AttributeError):
        return {}


def values(active):
    return {
        'Connected': 'true' if active.get('state') == 'connected' else '',
        'State': active.get('state', ''),
        'Profile': active.get('name', ''),
        'Type': active.get('type', ''),
    }


def run():
    monitor = xbmc.Monitor()
    shown = {}
    while True:
        current = values(read_active())
        for name in PROPERTIES:
            if current[name] != shown.get(name):
                HOME.setProperty('OSMCVPN.%s' % name, current[name])
        shown = current
        if monitor.waitForAbort(INTERVAL):
            break
    for name in PROPERTIES:
        HOME.clearProperty('OSMCVPN.%s' % name)
