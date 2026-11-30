# -*- coding: utf-8 -*-
"""
    Editor for one VPN namespace (Routing tab): name, VPN profile, routing mode, destinations or
    exceptions, kill switch and start at boot. Built from Kodi's own select and input dialogs.

    The helper validates everything again; checks here only give quicker feedback. Saving goes
    to the helper through osmc-actiond (group "vpn").

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import copy
import ipaddress
import re
import socket

import xbmc
import xbmcgui

from osmccommon import osmc_actions

from .common import GROUP, Busy, lang, show_result, yesno_default_no

POLICIES = ('only_listed', 'all_except', 'all', 'off')
POLICY_LABELS = {'off': 32115, 'only_listed': 32116, 'all_except': 32117, 'all': 32118}
POLICY_HINTS = {'only_listed': 32150, 'all_except': 32151, 'all': 32152, 'off': 32153}
KIND_LABELS = {'openvpn': 32001, 'wireguard': 32002}
MAX_ENTRIES = 256
RE_DOMAIN = re.compile(r'^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,62})(\.[a-z0-9]([a-z0-9-]{0,62}))+$')


def policy_label(policy):
    return lang(POLICY_LABELS.get(policy, 32115))


def profile_label(profile):
    if not profile:
        return '-'
    return '%s  ·  %s' % (lang(KIND_LABELS.get(profile.get('kind'), 32001)), profile.get('name', ''))


def entry_key(policy):
    """Which list the routing mode uses, or None."""
    return {'only_listed': 'rules', 'all_except': 'exceptions'}.get(policy)


def entry_label(entry):
    kind = lang(32148) if entry.get('type') == 'domain' else lang(32147)
    return '%s  ·  %s' % (entry.get('value', ''), kind)


def parse_address(text):
    """'203.0.113.10' -> ip entry, '198.51.100.0/24' -> cidr entry, else None."""
    text = (text or '').strip()
    try:
        net = ipaddress.ip_network(text, strict=False)
    except ValueError:
        return None
    single = net.prefixlen == net.max_prefixlen
    return {'type': 'ip' if single else 'cidr', 'value': str(net.network_address) if single else str(net)}


def parse_domain(text):
    text = (text or '').strip().lower().rstrip('.')
    if text.startswith('*.'):
        text = text[2:]
    return {'type': 'domain', 'value': text} if RE_DOMAIN.match(text) else None


def playing_host():
    """Host name or address of the server behind what Kodi is playing, or None."""
    player = xbmc.Player()
    if not player.isPlaying():
        return None
    try:
        url = player.getPlayingFile()
    except RuntimeError:
        return None
    url = url.split('|', 1)[0]                          # Kodi appends headers after |
    match = re.match(r'^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?(\[[0-9a-fA-F:.]+\]|[^/:?#]+)', url, re.I)
    if not match:
        return None
    host = match.group(1).strip('[]').lower()
    if host in ('localhost', '127.0.0.1', '::1'):
        return None
    return host


def current_addresses(host):
    try:
        answers = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return []
    return list(dict.fromkeys(a[4][0] for a in answers))[:16]


class NamespaceEditor(object):
    """Run with edit(); returns the stored label, or None if nothing was saved."""

    def __init__(self, existing, profiles, labels_in_use):
        self.dialog = xbmcgui.Dialog()
        self.profiles = profiles
        self.labels_in_use = set(labels_in_use)
        if existing:
            self.ns = copy.deepcopy(existing)
            self.labels_in_use.discard(existing.get('label'))
        else:
            self.ns = {'slot': None, 'label': '', 'profile': None, 'policy': 'only_listed',
                       'block_when_down': True, 'autostart': False, 'rules': [], 'exceptions': []}
        self.ns.setdefault('rules', [])
        self.ns.setdefault('exceptions', [])
        self.original = copy.deepcopy(self.ns)
        self.heading = lang(32125 if existing else 32124)

    # ---------------------------------------------------------------- main menu

    def rows(self):
        yes, no = lang(32041), lang(32042)
        ns = self.ns
        rows = [('label', '%s:  %s' % (lang(32112), ns['label'] or '-')),
                ('profile', '%s:  %s' % (lang(32113), profile_label(ns['profile']))),
                ('policy', '%s:  %s' % (lang(32114), policy_label(ns['policy'])))]
        key = entry_key(ns['policy'])
        if key:
            title = lang(32119 if key == 'rules' else 32120)
            rows.append(('entries', '%s:  %s' % (title, lang(32142) % len(ns[key]))))
        rows += [('block', '%s:  %s' % (lang(32121), yes if ns['block_when_down'] else no)),
                 ('autostart', '%s:  %s' % (lang(32122), yes if ns['autostart'] else no)),
                 ('save', '[B]%s[/B]' % lang(32123))]
        return rows

    def edit(self):
        while True:
            rows = self.rows()
            choice = self.dialog.select(self.heading, [label for _, label in rows])
            if choice < 0:
                if self.ns == self.original or yesno_default_no(self.heading, lang(32138),
                                                               nolabel=lang(32140), yeslabel=lang(32139)):
                    return None
                continue
            action = rows[choice][0]
            if action == 'label':
                self.edit_label()
            elif action == 'profile':
                self.choose_profile()
            elif action == 'policy':
                self.choose_policy()
            elif action == 'entries':
                self.edit_entries(entry_key(self.ns['policy']))
            elif action == 'block':
                self.ns['block_when_down'] = not self.ns['block_when_down']
            elif action == 'autostart':
                self.ns['autostart'] = not self.ns['autostart']
            elif action == 'save':
                stored = self.save()
                if stored:
                    return stored

    # ---------------------------------------------------------------- fields

    def edit_label(self):
        text = self.dialog.input(lang(32112), self.ns['label'], type=xbmcgui.INPUT_ALPHANUM)
        if text is None:
            return
        text = text.strip()[:32]
        if text and text in self.labels_in_use:
            self.dialog.ok(self.heading, lang(32137) % text)
            return
        if text:
            self.ns['label'] = text

    def choose_profile(self):
        if not self.profiles:
            self.dialog.ok(self.heading, lang(32134))
            return
        labels = [profile_label(p) for p in self.profiles]
        preselect = self.profiles.index(self.ns['profile']) if self.ns['profile'] in self.profiles else -1
        choice = self.dialog.select(lang(32113), labels, preselect=preselect)
        if choice >= 0:
            self.ns['profile'] = dict(self.profiles[choice])
            if not self.ns['label']:
                self.ns['label'] = self.profiles[choice]['name'][:32]

    def choose_policy(self):
        items = []
        for policy in POLICIES:
            item = xbmcgui.ListItem(policy_label(policy), lang(POLICY_HINTS[policy]))
            items.append(item)
        preselect = POLICIES.index(self.ns['policy']) if self.ns['policy'] in POLICIES else 0
        choice = self.dialog.select(lang(32114), items, preselect=preselect, useDetails=True)
        if choice >= 0:
            self.ns['policy'] = POLICIES[choice]
            if POLICIES[choice] in ('all_except', 'all'):
                xbmcgui.Dialog().notification(lang(32114), lang(32141), time=5000)

    # ---------------------------------------------------------------- destinations / exceptions

    def edit_entries(self, key):
        title = lang(32119 if key == 'rules' else 32120)
        while True:
            entries = self.ns[key]
            labels = [entry_label(e) for e in entries]
            actions = [('address', '[B]+ %s[/B]' % lang(32126)), ('domain', '[B]+ %s[/B]' % lang(32127)),
                       ('playing', '[B]+ %s[/B]' % lang(32128))]
            choice = self.dialog.select(title, labels + [label for _, label in actions])
            if choice < 0:
                return
            if choice < len(entries):
                value = entries[choice]['value']
                if self.dialog.yesno(title, lang(32129) % value, nolabel=lang(32015), yeslabel=lang(32144)):
                    del entries[choice]
                continue
            if len(entries) >= MAX_ENTRIES:
                continue
            action = actions[choice - len(entries)][0]
            if action == 'address':
                self.add_address(entries)
            elif action == 'domain':
                self.add_domain(entries)
            else:
                self.add_playing(entries)

    def add(self, entries, entry):
        if entry not in entries and len(entries) < MAX_ENTRIES:
            entries.append(entry)

    def add_address(self, entries):
        text = self.dialog.input(lang(32126), type=xbmcgui.INPUT_ALPHANUM)
        if not text:
            return
        entry = parse_address(text)
        if entry:
            self.add(entries, entry)
        else:
            self.dialog.ok(lang(32126), lang(32130))

    def add_domain(self, entries):
        text = self.dialog.input(lang(32127), type=xbmcgui.INPUT_ALPHANUM)
        if not text:
            return
        entry = parse_domain(text)
        if entry:
            self.add(entries, entry)
            xbmcgui.Dialog().notification(lang(32127), lang(32143), time=5000)
        else:
            self.dialog.ok(lang(32127), lang(32131))

    def add_playing(self, entries):
        """The playing stream's server: as an address, or as a domain plus its current addresses."""
        host = playing_host()
        if not host:
            self.dialog.ok(lang(32128), lang(32132))
            return
        entry = parse_address(host)
        if entry:
            self.add(entries, entry)
            self.dialog.ok(lang(32128), lang(32133) % (host, host))
            return
        domain = parse_domain(host)
        if not domain:
            self.dialog.ok(lang(32128), lang(32132))
            return
        self.add(entries, domain)
        addresses = current_addresses(host)
        for address in addresses:
            self.add(entries, {'type': 'ip', 'value': address})
        if addresses:
            self.dialog.ok(lang(32128), lang(32133) % (host, ', '.join(addresses)))
        else:
            self.dialog.ok(lang(32128), lang(32154) % host)

    # ---------------------------------------------------------------- save

    def save(self):
        ns = self.ns
        if not ns['label']:
            self.dialog.ok(self.heading, lang(32135))
            return None
        if not ns['profile']:
            self.dialog.ok(self.heading, lang(32136))
            return None
        if ns['label'] in self.labels_in_use:
            self.dialog.ok(self.heading, lang(32137) % ns['label'])
            return None
        payload = dict((k, ns[k]) for k in ('slot', 'label', 'profile', 'policy', 'block_when_down',
                                              'autostart', 'rules', 'exceptions'))
        try:
            with Busy():
                reply = osmc_actions.call(GROUP, 'routing_save', {'namespace': payload}, timeout=150)
        except osmc_actions.ActionError as error:
            self.dialog.ok(self.heading, str(error))
            return None
        show_result(lang(32110), reply.get('message'), reply.get('warnings'))
        return ns['label']
