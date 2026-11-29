# -*- coding: utf-8 -*-
"""
    VPN main window: tabs OpenVPN / WireGuard / Routing above the list of profiles or of
    VPN namespaces (Routing).

    OK on a profile selects it; Edit, Delete and Connect/Disconnect stay greyed out
    until a profile is selected. Delete asks twice. Only one VPN is connected at a time.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import xbmc
import xbmcgui

from . import helper_client
from .common import (ADDON_ID, CLOSE_ACTIONS, COLOUR_ERROR, COLOUR_MUTED, COLOUR_OK, COLOUR_WARN,
                     CONTEXT_ACTIONS, HOME, Busy, addon_path, coloured, lang, mark_expected, media,
                     show_result, yesno_default_no)
from .editor import EditorDialog
from .routing_editor import NamespaceEditor, entry_label, policy_label, profile_label

PROP = 'OSMCVPN.GUI.'

TAB_OPENVPN = 101
TAB_WIREGUARD = 102
TAB_ROUTING = 103
BTN_NEW = 201
BTN_EDIT = 202
BTN_DELETE = 203
BTN_CONNECT = 205
BTN_EXIT = 204
ENTRY_LIST = 500

TABS = {TAB_OPENVPN: 'openvpn', TAB_WIREGUARD: 'wireguard', TAB_ROUTING: 'routing'}

STATES = {
    'connected': (COLOUR_OK, 32092),
    'connecting': (COLOUR_WARN, 32093),
    'waiting': (COLOUR_WARN, 32094),
    'failed': (COLOUR_ERROR, 32095),
    'disconnected': (COLOUR_MUTED, 32096),
}
ACTIVE_STATES = ('connected', 'connecting', 'waiting')


def log(message, level=xbmc.LOGDEBUG):
    xbmc.log('[%s] %s' % (ADDON_ID, message), level)


def summary(kind, item):
    if kind == 'openvpn':
        parts = ['OpenVPN', item.get('remote') or item.get('config_name') or '']
        if item.get('username'):
            parts.append(item['username'])
    else:
        parts = ['WireGuard', item.get('endpoint', ''), item.get('address', '')]
    if item.get('autostart'):
        parts.append(lang(32097))
    return '  ·  '.join(p for p in parts if p)


def details(kind, item):
    def row(label_id, value):
        return '[B]%s[/B][CR]%s' % (lang(label_id), value if value else lang(32043))

    yes, no = lang(32041), lang(32042)
    colour, label = STATES.get(item.get('state'), (COLOUR_MUTED, 32096))
    rows = [row(32037, coloured(lang(label), colour))]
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
    key = {'only_listed': 'rules', 'all_except': 'exceptions'}.get(item.get('policy'))
    if key:
        parts.append(lang(32142) % len(item.get(key) or []))
    if item.get('autostart'):
        parts.append(lang(32097))
    return '  ·  '.join(p for p in parts if p)


def ns_details(item):
    def row(label_id, value):
        return '[B]%s[/B][CR]%s' % (lang(label_id), value if value else lang(32043))

    yes, no = lang(32041), lang(32042)
    colour, label = STATES.get(item.get('state'), (COLOUR_MUTED, 32096))
    rows = [row(32037, coloured(lang(label), colour)),
            row(32113, profile_label(item.get('profile'))),
            row(32114, policy_label(item.get('policy')))]
    key = {'only_listed': 'rules', 'all_except': 'exceptions'}.get(item.get('policy'))
    if key:
        entries = item.get(key) or []
        shown = '[CR]'.join(entry_label(e) for e in entries[:12])
        if len(entries) > 12:
            shown += '[CR]…'
        rows.append(row(32119 if key == 'rules' else 32120, shown))
    rows += [row(32121, yes if item.get('block_when_down', True) else no),
             row(32122, yes if item.get('autostart') else no)]
    return '[CR][CR]'.join(rows)


class VPNWindow(xbmcgui.WindowXMLDialog):

    def __init__(self, xml_filename, script_path, default_skin='Default', default_res='1080i', **kwargs):
        super(VPNWindow, self).__init__(xmlFilename=xml_filename, scriptPath=script_path,
                                        defaultSkin=default_skin, defaultRes=default_res)
        self.kind = None
        self.items = []
        self.profiles = []
        self.selected = None
        self.entry_list = None
        self._initialised = False

    # ---------------------------------------------------------------- lifecycle

    def onInit(self):
        if self._initialised:
            return
        self._initialised = True
        self.entry_list = self.getControl(ENTRY_LIST)
        self.switch_tab('openvpn')
        self.setFocusId(TAB_OPENVPN)

    def onFocus(self, control_id):
        if control_id in TABS:
            self.switch_tab(TABS[control_id])

    def onClick(self, control_id):
        if control_id in TABS:
            self.switch_tab(TABS[control_id])
        elif control_id == ENTRY_LIST:
            self.toggle_selection(self.entry_list.getSelectedPosition())
        elif control_id == BTN_NEW:
            self.open_editor(None)
        elif control_id == BTN_EDIT and self.selected is not None:
            self.open_editor(self.items[self.selected])
        elif control_id == BTN_DELETE and self.selected is not None:
            self.delete_selected()
        elif control_id == BTN_CONNECT and self.selected is not None:
            self.connect_toggle()
        elif control_id == BTN_EXIT:
            self.close()

    def onAction(self, action):
        action_id = action.getId()
        if action_id in CLOSE_ACTIONS:
            self.close()
        elif action_id in CONTEXT_ACTIONS and self.getFocusId() == ENTRY_LIST:
            position = self.entry_list.getSelectedPosition()
            if not 0 <= position < len(self.items):
                return
            if self.selected != position:
                self.toggle_selection(position)
            active = self.items[position].get('state') in ACTIVE_STATES
            choice = xbmcgui.Dialog().contextmenu([lang(32008 if active else 32007), lang(32004), lang(32005)])
            if choice == 0:
                self.connect_toggle()
            elif choice == 1:
                self.open_editor(self.items[self.selected])
            elif choice == 2:
                self.delete_selected()

    # ---------------------------------------------------------------- tabs & list

    def switch_tab(self, kind):
        if kind == self.kind:
            return
        self.kind = kind
        HOME.setProperty(PROP + 'Tab', kind)
        HOME.setProperty(PROP + 'EmptyText', lang({'openvpn': 32009, 'wireguard': 32010,
                                                   'routing': 32111}[kind]))
        self.refresh()

    def refresh(self, keep_name=None):
        try:
            if self.kind == 'routing':
                reply = helper_client.call('routing_list', {})
                self.profiles = reply.get('profiles', [])
            else:
                reply = helper_client.call('list', {'kind': self.kind})
            self.items = reply.get('items', [])
        except helper_client.NotInstalled:
            self.items = []
            HOME.setProperty(PROP + 'EmptyText', lang(32146))
        except helper_client.HelperError as error:
            self.items = []
            xbmcgui.Dialog().ok(lang(32083), str(error))

        self.selected = None
        listitems = []
        for index, item in enumerate(self.items):
            name = self.item_name(item)
            if self.kind == 'routing':
                second, info = ns_summary(item), ns_details(item)
            else:
                second, info = summary(self.kind, item), details(self.kind, item)
            listitem = xbmcgui.ListItem(label=name, label2=second, offscreen=True)
            colour, label_id = STATES.get(item.get('state'), (COLOUR_MUTED, 32096))
            listitem.setProperty('state', coloured(lang(label_id), colour))
            listitem.setProperty('active', 'true' if item.get('state') in ACTIVE_STATES else '')
            listitem.setProperty('details', info)
            listitems.append(listitem)
            if keep_name and name == keep_name:
                self.selected = index

        self.entry_list.reset()
        self.entry_list.addItems(listitems)
        if self.selected is not None:
            self.entry_list.getListItem(self.selected).select(True)
            self.entry_list.selectItem(self.selected)
        HOME.setProperty(PROP + 'Empty', '' if self.items else 'true')
        self.update_buttons()

    def item_name(self, item):
        return item.get('label' if self.kind == 'routing' else 'name', '')

    def toggle_selection(self, position):
        if not 0 <= position < len(self.items):
            return
        if self.selected is not None:
            self.entry_list.getListItem(self.selected).select(False)
        if self.selected == position:
            self.selected = None
        else:
            self.selected = position
            self.entry_list.getListItem(position).select(True)
        self.update_buttons()

    def update_buttons(self):
        enabled = self.selected is not None
        for control_id in (BTN_EDIT, BTN_DELETE, BTN_CONNECT):
            self.getControl(control_id).setEnabled(enabled)
        active = enabled and self.items[self.selected].get('state') in ACTIVE_STATES
        self.getControl(BTN_CONNECT).setLabel(lang(32008 if active else 32007))

    # ---------------------------------------------------------------- actions

    def open_editor(self, existing):
        if self.kind == 'routing':
            labels = [item.get('label', '') for item in self.items]
            stored = NamespaceEditor(existing, self.profiles, labels).edit()
            if stored:
                self.refresh(keep_name=stored)
            return
        editor = EditorDialog('VPNEditor_OSMC.xml', addon_path(), 'Default', '1080i',
                              kind=self.kind, existing=existing)
        editor.doModal()
        stored_name = editor.stored_name
        del editor
        if stored_name:
            self.refresh(keep_name=stored_name)

    def connect_toggle(self):
        item = self.items[self.selected]
        name = self.item_name(item)
        mark_expected()
        try:
            with Busy():
                if self.kind == 'routing':
                    active = item.get('state') in ACTIVE_STATES
                    reply = helper_client.call('ns_stop' if active else 'ns_start', {'slot': item['slot']},
                                               timeout=150)
                    icon = media('vpn_off.png' if active else 'vpn_on.png')
                elif item.get('state') in ACTIVE_STATES:
                    reply = helper_client.call('disconnect', {})
                    icon = media('vpn_off.png')
                else:
                    reply = helper_client.call('connect', {'kind': self.kind, 'name': name}, timeout=90)
                    icon = media('vpn_on.png')
        except helper_client.HelperError as error:
            xbmcgui.Dialog().ok(lang(32083), str(error))
            self.refresh(keep_name=name)
            return
        show_result(lang(32000), reply.get('message'), reply.get('warnings'), icon)
        self.refresh(keep_name=name)

    def delete_selected(self):
        if self.kind == 'routing':
            self.delete_namespace()
            return
        name = self.items[self.selected].get('name', '')
        heading = lang(32005)
        if not xbmcgui.Dialog().yesno(heading, lang(32079) % name, nolabel=lang(32015), yeslabel=lang(32005)):
            return
        if not yesno_default_no(heading, lang(32080) % name, nolabel=lang(32084), yeslabel=lang(32005)):
            return
        mark_expected()
        try:
            with Busy():
                reply = helper_client.call('delete', {'kind': self.kind, 'name': name})
        except helper_client.HelperError as error:
            xbmcgui.Dialog().ok(lang(32083), str(error))
            return
        show_result(lang(32081), reply.get('message'), reply.get('warnings'))
        self.refresh()


    def delete_namespace(self):
        item = self.items[self.selected]
        if not yesno_default_no(lang(32005), lang(32145) % item.get('label', ''),
                                nolabel=lang(32015), yeslabel=lang(32005)):
            return
        mark_expected()
        try:
            with Busy():
                reply = helper_client.call('routing_delete', {'slot': item['slot']}, timeout=90)
        except helper_client.HelperError as error:
            xbmcgui.Dialog().ok(lang(32083), str(error))
            return
        show_result(lang(32110), reply.get('message'), reply.get('warnings'))
        self.refresh()


def open_main_window():
    window = VPNWindow('VPN_OSMC.xml', addon_path(), 'Default', '1080i')
    try:
        window.doModal()
    finally:
        del window
        for name in ('Tab', 'Empty', 'EmptyText'):
            HOME.clearProperty(PROP + name)
