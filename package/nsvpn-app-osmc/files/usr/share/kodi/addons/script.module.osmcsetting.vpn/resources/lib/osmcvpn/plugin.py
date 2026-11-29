# -*- coding: utf-8 -*-
"""
    VPN as a My OSMC plugin folder:
        ?module=osmcvpn                                     OpenVPN, WireGuard, Routing
        ?module=osmcvpn&folder=openvpn|wireguard            the profiles of one kind
        ?module=osmcvpn&folder=routing                      the VPN namespaces
        ?module=osmcvpn&kind=<kind>&name=<name>             a profile: Connect/Disconnect, Edit, Delete
        ?module=osmcvpn&slot=<slot>                         a VPN namespace: the same
        ?module=osmcvpn&action=new&kind=<kind>|routing      a new profile or namespace
        ?module=osmcvpn&action=<action>&kind=..&name=..     connect, disconnect, edit, delete
        ?module=osmcvpn&action=<action>&slot=<slot>         the same for a namespace

    Everything comes from the root helper (helper_client). Selecting a profile or a
    namespace offers its actions; the context menu has them too. Only one VPN runs
    at a time, the helper stops any other. The settings service refreshes the folder
    while it shows when a VPN starts or stops elsewhere (watcher.py).

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import os
from urllib.parse import urlencode

import xbmcgui
import xbmcplugin

from . import helper_client
from .common import (Busy, is_active, lang, media, refresh_folder, show_result, state_label,
                     yesno_default_no)
from .editor import ProfileEditor
from .routing_editor import NamespaceEditor, entry_key, entry_label, policy_label, profile_label

MODULE_ID = 'osmcvpn'
BASE_URL = 'plugin://service.osmc.settings/'

KINDS = ('openvpn', 'wireguard')
ROUTING = 'routing'
FOLDERS = KINDS + (ROUTING,)

FOLDER_LABELS = {'openvpn': 32001, 'wireguard': 32002, ROUTING: 32110}
NEW_LABELS = {'openvpn': 32016, 'wireguard': 32018, ROUTING: 32124}
NEW_HINTS = {'openvpn': 32009, 'wireguard': 32010, ROUTING: 32111}

# the module's icon, the art for the folders and the New… items
ICON = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'osmc', 'FO_Icon.png')


def url(**params):
    return '%s?%s' % (BASE_URL, urlencode(dict(module=MODULE_ID, **params)))


def label(name, *details):
    """ 'name  •  detail  •  detail', the way the other My OSMC folders show it """
    details = [d for d in details if d]
    if not details:
        return name
    return '%s  [LIGHT]•  %s[/LIGHT]' % (name, '  •  '.join(details))


# ---------------------------------------------------------------- texts for profiles and namespaces

def summary(kind, item):
    """ label2: what identifies the profile besides its name """
    if kind == 'openvpn':
        parts = [item.get('remote') or item.get('config_name') or '', item.get('username', '')]
    else:
        parts = [item.get('endpoint', ''), item.get('address', '')]
    return '  ·  '.join(p for p in parts if p)


def row(label_id, value):
    return '[B]%s[/B][CR]%s' % (lang(label_id), value if value else lang(32043))


def details(kind, item):
    """ the plot: everything about a profile """
    yes, no = lang(32041), lang(32042)
    rows = [row(32037, state_label(item, coloured_text=True))]
    if kind == 'openvpn':
        rows += [row(32038, item.get('remote')),
                 row(32021, item.get('config_name')),
                 row(32022, item.get('username')),
                 row(32025, yes if item.get('dns') else no)]
    else:
        rows += [row(32033, item.get('endpoint')),
                 row(32029, item.get('address')),
                 row(32030, item.get('dns')),
                 row(32034, item.get('allowed_ips')),
                 row(32039, item.get('public_key')),
                 row(32040, item.get('iface'))]
    rows.append(row(32026, yes if item.get('autostart') else no))
    if item.get('namespace'):
        rows.append(row(32149, item['namespace']))
    return '[CR][CR]'.join(rows)


def ns_summary(item):
    parts = [profile_label(item.get('profile')), policy_label(item.get('policy'))]
    key = entry_key(item.get('policy'))
    if key:
        parts.append(lang(32142) % len(item.get(key) or []))
    return '  ·  '.join(p for p in parts if p)


def ns_details(item):
    yes, no = lang(32041), lang(32042)
    rows = [row(32037, state_label(item, coloured_text=True)),
            row(32113, profile_label(item.get('profile'))),
            row(32114, policy_label(item.get('policy')))]
    key = entry_key(item.get('policy'))
    if key:
        entries = item.get(key) or []
        shown = '[CR]'.join(entry_label(e) for e in entries[:12])
        if len(entries) > 12:
            shown += '[CR]…'
        rows.append(row(32119 if key == 'rules' else 32120, shown))
    rows += [row(32121, yes if item.get('block_when_down', True) else no),
             row(32122, yes if item.get('autostart') else no)]
    return '[CR][CR]'.join(rows)


class VPNPlugin(object):

    def __init__(self, handle, params):
        self.handle = handle
        self.params = params
        self.dialog = xbmcgui.Dialog()

    def run(self):
        params = self.params
        if 'action' in params:
            self.do_action(params['action'])
        elif 'slot' in params:
            self.namespace_menu(params['slot'])
        elif params.get('kind') in KINDS and 'name' in params:
            self.profile_menu(params['kind'], params['name'])
        elif params.get('folder') in KINDS:
            self.list_profiles(params['folder'])
        elif params.get('folder') == ROUTING:
            self.list_namespaces()
        else:
            self.list_root()

    # ---- helpers -------------------------------------------------------------------------

    def call(self, action, payload=None, timeout=120, busy=False):
        """ The helper's reply, or None after showing what went wrong """
        try:
            if busy:
                with Busy():
                    return helper_client.call(action, payload, timeout)
            return helper_client.call(action, payload, timeout)
        except helper_client.HelperError as error:
            self.dialog.ok(lang(32083), str(error))
            return None

    def end_directory(self, items, category):
        if items is None:
            xbmcplugin.endOfDirectory(self.handle, succeeded=False)
            return
        xbmcplugin.setPluginCategory(self.handle, category)
        xbmcplugin.addDirectoryItems(self.handle, items, len(items))
        xbmcplugin.endOfDirectory(self.handle, succeeded=True, cacheToDisc=False)

    @staticmethod
    def list_item(text, second='', plot='', icon=ICON, selected=False):
        list_item = xbmcgui.ListItem(text, second, offscreen=True)
        list_item.setArt({'icon': icon, 'thumb': icon})
        if plot:
            list_item.getVideoInfoTag().setPlot(plot)
            list_item.setProperty('description', plot)
        if selected:
            list_item.select(True)  # skins draw it in their selected colour
        return list_item

    def new_item(self, folder):
        list_item = self.list_item('%s…' % lang(NEW_LABELS[folder]), plot=lang(NEW_HINTS[folder]))
        return url(action='new', kind=folder), list_item, False

    @staticmethod
    def actions(active):
        """ (label, action) for a profile or a namespace, as menu and context menu """
        return [(lang(32008 if active else 32007), 'disconnect' if active else 'connect'),
                (lang(32004), 'edit'),
                (lang(32005), 'delete')]

    def context_menu(self, active, **target):
        return [(text, 'RunPlugin(%s)' % url(action=action, **target))
                for text, action in self.actions(active)]

    # ---- the VPN folder ------------------------------------------------------------------

    def list_root(self):
        status = self.call('status')
        routing = self.call('routing_list') if status is not None else None
        if status is None or routing is None:
            self.end_directory(None, lang(32000))
            return

        items = []
        for kind in KINDS:
            active = next(iter(p for p in status.get('active', []) if p.get('kind') == kind), None)
            count = len([p for p in status.get('profiles', []) if p.get('kind') == kind])
            if active:
                text = label(lang(FOLDER_LABELS[kind]), active.get('name', ''), state_label(active))
            else:
                text = label(lang(FOLDER_LABELS[kind]), lang(32160) % count if count else '')
            items.append((url(folder=kind), self.list_item(text, selected=bool(active)), True))

        namespaces = routing.get('items', [])
        active = next(iter(ns for ns in namespaces if is_active(ns)), None)
        if active:
            text = label(lang(FOLDER_LABELS[ROUTING]), active.get('label', ''), state_label(active))
        else:
            text = label(lang(FOLDER_LABELS[ROUTING]),
                         lang(32161) % len(namespaces) if namespaces else '')
        items.append((url(folder=ROUTING), self.list_item(text, selected=bool(active)), True))

        self.end_directory(items, lang(32000))

    # ---- profiles ------------------------------------------------------------------------

    def profiles(self, kind):
        reply = self.call('list', {'kind': kind})
        return None if reply is None else reply.get('items', [])

    def find_profile(self, kind, name):
        return next(iter(p for p in self.profiles(kind) or [] if p.get('name') == name), None)

    def list_profiles(self, kind):
        profiles = self.profiles(kind)
        if profiles is None:
            self.end_directory(None, lang(FOLDER_LABELS[kind]))
            return

        items = []
        for item in profiles:
            name = item.get('name', '')
            active = is_active(item)
            text = label(name, state_label(item), lang(32097) if item.get('autostart') else '')
            list_item = self.list_item(text, summary(kind, item), details(kind, item),
                                       icon=media('vpn_on.png' if active else 'vpn_off.png'),
                                       selected=active)
            list_item.addContextMenuItems(self.context_menu(active, kind=kind, name=name))
            items.append((url(kind=kind, name=name), list_item, False))

        items.append(self.new_item(kind))
        self.end_directory(items, lang(FOLDER_LABELS[kind]))

    def profile_menu(self, kind, name):
        item = self.find_profile(kind, name)
        if item is None:
            refresh_folder()
            return
        actions = self.actions(is_active(item))
        choice = self.dialog.select(name, [text for text, _ in actions])
        if choice >= 0:
            self.profile_action(actions[choice][1], kind, name)

    def profile_action(self, action, kind, name):
        if action == 'connect':
            reply = self.call('connect', {'kind': kind, 'name': name}, timeout=90, busy=True)
            if reply is not None:
                show_result(lang(32000), reply.get('message'), reply.get('warnings'), media('vpn_on.png'))
        elif action == 'disconnect':
            reply = self.call('disconnect', {}, busy=True)
            if reply is not None:
                show_result(lang(32000), reply.get('message'), reply.get('warnings'), media('vpn_off.png'))
        elif action == 'edit':
            existing = self.find_profile(kind, name)
            if existing is None or not ProfileEditor(kind, existing).edit():
                return
        elif action == 'delete':
            if not self.delete_profile(kind, name):
                return
        refresh_folder()

    def delete_profile(self, kind, name):
        heading = lang(32005)
        if not self.dialog.yesno(heading, lang(32079) % name, nolabel=lang(32015), yeslabel=lang(32005)):
            return False
        if not yesno_default_no(heading, lang(32080) % name, nolabel=lang(32084), yeslabel=lang(32005)):
            return False
        reply = self.call('delete', {'kind': kind, 'name': name}, busy=True)
        if reply is None:
            return False
        show_result(lang(32081), reply.get('message'), reply.get('warnings'))
        return True

    # ---- VPN namespaces (Routing) --------------------------------------------------------

    def routing(self):
        return self.call('routing_list', {})

    @staticmethod
    def find_namespace(routing, slot):
        return next(iter(ns for ns in routing.get('items', []) if str(ns.get('slot')) == str(slot)), None)

    def list_namespaces(self):
        routing = self.routing()
        if routing is None:
            self.end_directory(None, lang(FOLDER_LABELS[ROUTING]))
            return

        items = []
        for item in routing.get('items', []):
            active = is_active(item)
            text = label(item.get('label', ''), state_label(item),
                         lang(32097) if item.get('autostart') else '')
            list_item = self.list_item(text, ns_summary(item), ns_details(item),
                                       icon=media('vpn_on.png' if active else 'vpn_off.png'),
                                       selected=active)
            list_item.addContextMenuItems(self.context_menu(active, slot=item['slot']))
            items.append((url(slot=item['slot']), list_item, False))

        items.append(self.new_item(ROUTING))
        self.end_directory(items, lang(FOLDER_LABELS[ROUTING]))

    def namespace_menu(self, slot):
        routing = self.routing()
        item = self.find_namespace(routing, slot) if routing else None
        if item is None:
            refresh_folder()
            return
        actions = self.actions(is_active(item))
        choice = self.dialog.select(item.get('label', ''), [text for text, _ in actions])
        if choice >= 0:
            self.namespace_action(actions[choice][1], slot, routing)

    def namespace_action(self, action, slot, routing=None):
        routing = routing or self.routing()
        item = self.find_namespace(routing, slot) if routing else None
        if item is None:
            refresh_folder()
            return

        if action in ('connect', 'disconnect'):
            stopping = action == 'disconnect'
            reply = self.call('ns_stop' if stopping else 'ns_start', {'slot': item['slot']},
                              timeout=150, busy=True)
            if reply is not None:
                show_result(lang(32000), reply.get('message'), reply.get('warnings'),
                            media('vpn_off.png' if stopping else 'vpn_on.png'))
        elif action == 'edit':
            if not self.edit_namespace(routing, item):
                return
        elif action == 'delete':
            if not self.delete_namespace(item):
                return
        refresh_folder()

    @staticmethod
    def edit_namespace(routing, existing=None):
        labels = [ns.get('label', '') for ns in routing.get('items', [])]
        return NamespaceEditor(existing, routing.get('profiles', []), labels).edit()

    def delete_namespace(self, item):
        if not yesno_default_no(lang(32005), lang(32145) % item.get('label', ''),
                                nolabel=lang(32015), yeslabel=lang(32005)):
            return False
        reply = self.call('routing_delete', {'slot': item['slot']}, timeout=90, busy=True)
        if reply is None:
            return False
        show_result(lang(32110), reply.get('message'), reply.get('warnings'))
        return True

    # ---- actions -------------------------------------------------------------------------

    def do_action(self, action):
        params = self.params
        kind = params.get('kind')

        if action == 'new':
            if kind in KINDS:
                stored = ProfileEditor(kind).edit()
            elif kind == ROUTING:
                routing = self.routing()
                stored = self.edit_namespace(routing) if routing is not None else None
            else:
                stored = None
            if stored:
                refresh_folder()

        elif 'slot' in params:
            self.namespace_action(action, params['slot'])

        elif kind in KINDS and 'name' in params:
            self.profile_action(action, kind, params['name'])


def run(handle, params):
    VPNPlugin(handle, params).run()
