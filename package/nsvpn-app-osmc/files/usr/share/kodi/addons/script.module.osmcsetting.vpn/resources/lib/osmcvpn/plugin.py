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

    Everything comes from the root helper, run by osmc-actiond (group "vpn"). Connecting a
    profile and starting, stopping or deleting a VPN namespace run as backend jobs behind a
    progress dialog, where Cancel leaves them running in the background (a notification
    tells how they ended). Selecting a profile or a namespace offers its actions; the
    context menu has them too. Only one VPN runs at a time, the helper stops any other.
    The settings service refreshes the folder while it shows when a VPN starts or stops
    elsewhere (watcher.py).

    SPDX-License-Identifier: GPL-2.0-or-later
"""

from osmccommon import osmc_actions
from osmccommon.osmc_folder import FolderPlugin
from osmccommon.osmc_ui import label

from .common import (ADDON_ID, GROUP, MODULE_ID, is_active, lang, media, refresh_folder, show_result,
                     state_label, yesno_default_no)
from .editor import ProfileEditor
from .routing_editor import NamespaceEditor, entry_key, entry_label, policy_label, profile_label

KINDS = ('openvpn', 'wireguard')
ROUTING = 'routing'
FOLDERS = KINDS + (ROUTING,)

FOLDER_LABELS = {'openvpn': 32001, 'wireguard': 32002, ROUTING: 32110}
NEW_LABELS = {'openvpn': 32016, 'wireguard': 32018, ROUTING: 32124}
NEW_HINTS = {'openvpn': 32009, 'wireguard': 32010, ROUTING: 32111}

# how long these usually take, for the progress bar when the helper reports none
EXPECTED_SECONDS = {'connect': 15, 'ns_start': 25, 'ns_stop': 10, 'routing_delete': 10}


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


def run_job(action, payload, message, icon):
    """A slow helper action as a backend job: its reply, or None (failed, said why; or left
    running in the background, where the backend reports its end)."""
    reply = osmc_actions.run_job(lang(32000), GROUP, action, payload, message=message,
                                 expected=EXPECTED_SECONDS.get(action), show_success=False)
    if reply is not None:
        show_result(lang(32000), reply.get('message'), reply.get('warnings'), media(icon))
    return reply


class VPNPlugin(FolderPlugin):
    ADDON_ID = ADDON_ID
    MODULE_ID = MODULE_ID
    ERROR_HEADING = 32083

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

    def helper(self, action, payload=None, timeout=120, busy=False):
        """ The helper's reply, or None after showing what went wrong """
        return self.call(GROUP, action, payload, timeout=timeout, busy=busy)

    def new_item(self, folder):
        return self.entry_item('%s…' % lang(NEW_LABELS[folder]), {'action': 'new', 'kind': folder},
                               plot=lang(NEW_HINTS[folder]))

    @staticmethod
    def actions(active):
        """ (label, action) for a profile or a namespace, as menu and context menu """
        return [(lang(32008 if active else 32007), 'disconnect' if active else 'connect'),
                (lang(32004), 'edit'),
                (lang(32005), 'delete')]

    # ---- the VPN folder ------------------------------------------------------------------

    def list_root(self):
        status = self.helper('status')
        routing = self.helper('routing_list') if status is not None else None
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
            items.append(self.entry_item(text, {'folder': kind}, folder=True, selected=bool(active)))

        namespaces = routing.get('items', [])
        active = next(iter(ns for ns in namespaces if is_active(ns)), None)
        if active:
            text = label(lang(FOLDER_LABELS[ROUTING]), active.get('label', ''), state_label(active))
        else:
            text = label(lang(FOLDER_LABELS[ROUTING]),
                         lang(32161) % len(namespaces) if namespaces else '')
        items.append(self.entry_item(text, {'folder': ROUTING}, folder=True, selected=bool(active)))

        self.end_directory(items, lang(32000))

    # ---- profiles ------------------------------------------------------------------------

    def profiles(self, kind):
        reply = self.helper('list', {'kind': kind})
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
            items.append(self.entry_item(
                text, {'kind': kind, 'name': name}, second=summary(kind, item), plot=details(kind, item),
                icon=media('vpn_on.png' if active else 'vpn_off.png'), selected=active,
                context=self.context_menu(self.actions(active), kind=kind, name=name)))

        items.append(self.new_item(kind))
        self.end_directory(items, lang(FOLDER_LABELS[kind]))

    def profile_menu(self, kind, name):
        item = self.find_profile(kind, name)
        if item is None:
            refresh_folder()
            return
        choice = self.choose(name, self.actions(is_active(item)))
        if choice:
            self.profile_action(choice, kind, name)

    def profile_action(self, action, kind, name):
        if action == 'connect':
            run_job('connect', {'kind': kind, 'name': name}, lang(32163) % name, 'vpn_on.png')
        elif action == 'disconnect':
            reply = self.helper('disconnect', {}, busy=True)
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
        reply = self.helper('delete', {'kind': kind, 'name': name}, busy=True)
        if reply is None:
            return False
        show_result(lang(32081), reply.get('message'), reply.get('warnings'))
        return True

    # ---- VPN namespaces (Routing) --------------------------------------------------------

    def routing(self):
        return self.helper('routing_list', {})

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
            items.append(self.entry_item(
                text, {'slot': item['slot']}, second=ns_summary(item), plot=ns_details(item),
                icon=media('vpn_on.png' if active else 'vpn_off.png'), selected=active,
                context=self.context_menu(self.actions(active), slot=item['slot'])))

        items.append(self.new_item(ROUTING))
        self.end_directory(items, lang(FOLDER_LABELS[ROUTING]))

    def namespace_menu(self, slot):
        routing = self.routing()
        item = self.find_namespace(routing, slot) if routing else None
        if item is None:
            refresh_folder()
            return
        choice = self.choose(item.get('label', ''), self.actions(is_active(item)))
        if choice:
            self.namespace_action(choice, slot, routing)

    def namespace_action(self, action, slot, routing=None):
        routing = routing or self.routing()
        item = self.find_namespace(routing, slot) if routing else None
        if item is None:
            refresh_folder()
            return

        name = item.get('label', '')
        if action == 'connect':
            run_job('ns_start', {'slot': item['slot']}, lang(32164) % name, 'vpn_on.png')
        elif action == 'disconnect':
            run_job('ns_stop', {'slot': item['slot']}, lang(32165) % name, 'vpn_off.png')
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
        reply = osmc_actions.run_job(lang(32110), GROUP, 'routing_delete', {'slot': item['slot']},
                                     message=lang(32166) % item.get('label', ''),
                                     expected=EXPECTED_SECONDS['routing_delete'], show_success=False)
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
    VPNPlugin.entry(handle, params)
