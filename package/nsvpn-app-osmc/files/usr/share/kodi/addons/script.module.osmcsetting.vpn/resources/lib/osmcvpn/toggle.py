# -*- coding: utf-8 -*-
"""
    "VPN on/off" in Programs (script.osmc.vpntoggle): one click turns the VPN off if
    anything is up (a profile or a VPN namespace), otherwise connects the last used
    profile or namespace. With nothing used yet, or with "Ask which VPN to connect"
    on, it offers the profiles and namespaces to choose from.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import xbmc
import xbmcgui

from . import helper_client
from .common import Busy, lang, media, show_result
from .routing_editor import profile_label

VPN_FOLDER = 'plugin://service.osmc.settings/?module=osmcvpn'


def target_label(target):
    if target.get('kind') == 'namespace':
        return '%s  ·  %s' % (lang(32110), target.get('name', ''))  # Routing · label
    return profile_label(target)


class Toggle(object):

    def __init__(self, ask=False):
        self.ask = ask
        self.dialog = xbmcgui.Dialog()

    def call(self, action, payload=None, timeout=120):
        try:
            with Busy():
                return helper_client.call(action, payload or {}, timeout)
        except helper_client.HelperError as error:
            self.dialog.ok(lang(32105), str(error))  # Toggling VPN failed
            return None

    def run(self):
        status = self.call('status')
        if status is None:
            return
        if status.get('active') or status.get('namespaces'):
            self.turn_off(status)
        else:
            self.turn_on(status)

    def turn_off(self, status):
        messages, warnings = [], []
        if status.get('active'):
            reply = self.call('disconnect')
            if reply is None:
                return
            messages.append(reply.get('message', ''))
            warnings += reply.get('warnings') or []
        for ns in status.get('namespaces') or []:
            reply = self.call('ns_stop', {'slot': ns['slot']}, timeout=90)
            if reply is None:
                return
            messages.append(reply.get('message', ''))
            warnings += reply.get('warnings') or []
        show_result(lang(32000), ' '.join(m for m in messages if m) or lang(32099), warnings,
                    media('vpn_off.png'))

    def choices(self, status):
        """ the profiles, then the namespaces that have a routing mode """
        targets = [dict(p) for p in status.get('profiles') or []]
        routing = self.call('routing_list')
        for ns in (routing or {}).get('items', []):
            if ns.get('policy') != 'off':
                targets.append({'kind': 'namespace', 'slot': ns['slot'], 'name': ns.get('label', '')})
        return targets

    def choose(self, status):
        targets = self.choices(status)
        if not targets:
            self.dialog.ok(lang(32000), lang(32101))  # No VPN profiles yet. Add one in My OSMC > VPN.
            xbmc.executebuiltin('ActivateWindow(Programs,%s,return)' % VPN_FOLDER)
            return None
        last = status.get('last') or {}
        preselect = next(iter(i for i, t in enumerate(targets)
                              if t.get('kind') == last.get('kind') and
                              t.get('name') == last.get('name')), -1)
        choice = self.dialog.select(lang(32102), [target_label(t) for t in targets],
                                    preselect=preselect)
        return targets[choice] if choice >= 0 else None

    def turn_on(self, status):
        target = None if self.ask else status.get('last')
        if not target:
            target = self.choose(status)
        if not target:
            return

        if target.get('kind') == 'namespace':
            reply = self.call('ns_start', {'slot': target['slot']}, timeout=150)
        else:
            reply = self.call('connect', {'kind': target['kind'], 'name': target['name']}, timeout=90)
        if reply is None:
            return
        show_result(lang(32000), reply.get('message') or lang(32098) % target.get('name', ''),
                    reply.get('warnings'), media('vpn_on.png'))


def run(ask=False):
    Toggle(ask).run()
