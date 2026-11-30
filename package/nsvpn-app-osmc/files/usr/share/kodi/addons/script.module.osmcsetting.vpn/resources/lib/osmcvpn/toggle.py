# -*- coding: utf-8 -*-
"""
    "VPN on/off" in Programs (script.osmc.vpntoggle): one click turns the VPN off if
    anything is up (a profile or a VPN namespace), otherwise connects the last used
    profile or namespace. With nothing used yet, or with "Ask which VPN to connect"
    on, it offers the profiles and namespaces to choose from.

    It talks to the helper through osmc-actiond (group "vpn"); connecting and starting or
    stopping a VPN namespace run as backend jobs behind a progress dialog, where Cancel
    leaves them running in the background.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import xbmc
import xbmcgui

from osmccommon import osmc_actions

from .common import GROUP, Busy, lang, media, show_result
from .routing_editor import profile_label

VPN_FOLDER = 'plugin://service.osmc.settings/?module=osmcvpn'
EXPECTED_SECONDS = {'connect': 15, 'ns_start': 25, 'ns_stop': 10}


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
                return osmc_actions.call(GROUP, action, payload or {}, timeout)
        except osmc_actions.ActionError as error:
            self.dialog.ok(lang(32105), str(error))  # Toggling VPN failed
            return None

    @staticmethod
    def job(action, payload, message):
        """A slow step as a backend job: its reply, or None (failed, said why; or left
        running in the background, where the backend reports how it ended)."""
        return osmc_actions.run_job(lang(32000), GROUP, action, payload, message=message,
                                    expected=EXPECTED_SECONDS.get(action), show_success=False)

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
            reply = self.job('ns_stop', {'slot': ns['slot']}, lang(32165) % ns.get('label', ns['slot']))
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

        name = target.get('name', '')
        if target.get('kind') == 'namespace':
            reply = self.job('ns_start', {'slot': target['slot']}, lang(32164) % name)
        else:
            reply = self.job('connect', {'kind': target['kind'], 'name': name}, lang(32163) % name)
        if reply is None:
            return
        show_result(lang(32000), reply.get('message') or lang(32098) % name,
                    reply.get('warnings'), media('vpn_on.png'))


def run(ask=False):
    Toggle(ask).run()
