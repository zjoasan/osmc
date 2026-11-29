# -*- coding: utf-8 -*-
"""
    Remote Storage main window.

    Two tabs (Mounts / Shares) above a list of the existing entries.
    OK on an entry selects it, which enables Edit and Delete (greyed out otherwise).
    New and Edit open the editor dialog; Delete asks twice before removing anything.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import xbmc
import xbmcgui

from . import helper_client
from .common import (ADDON_ID, CLOSE_ACTIONS, COLOUR_ERROR, COLOUR_MUTED, COLOUR_OK, COLOUR_WARN,
                     CONTEXT_ACTIONS, Busy, addon_path, coloured, lang, show_warnings,
                     yesno_default_no)
from .editor import EditorDialog

HOME = xbmcgui.Window(10000)
PROP = 'RemoteStorage.'

TAB_MOUNTS = 101
TAB_SHARES = 102
BTN_NEW = 201
BTN_EDIT = 202
BTN_DELETE = 203
BTN_EXIT = 204
ENTRY_LIST = 500

TABS = {TAB_MOUNTS: 'mount', TAB_SHARES: 'share'}

STATES = {
    'mounted': (COLOUR_OK, 32089),
    'ready': (COLOUR_WARN, 32090),
    'failed': (COLOUR_ERROR, 32091),
    'disabled': (COLOUR_MUTED, 32092),
    'shared': (COLOUR_OK, 32093),
    'inactive': (COLOUR_MUTED, 32094),
}

PROTO_LABELS = {'cifs': 'SMB', 'nfs': 'NFS', 'smb': 'Samba'}


def log(message, level=xbmc.LOGDEBUG):
    xbmc.log('[%s] %s' % (ADDON_ID, message), level)


def mount_remote(item):
    if item.get('proto') == 'cifs':
        return '//%s/%s' % (item.get('server', ''), item.get('remote', ''))
    return '%s:%s' % (item.get('server', ''), item.get('remote', ''))


def summary(kind, item):
    proto = PROTO_LABELS.get(item.get('proto'), '?')
    if kind == 'mount':
        parts = [proto, mount_remote(item), item.get('local', '')]
    else:
        parts = [proto, item.get('path', '')]
    if item.get('readonly'):
        parts.append(lang(32098))
    return '  ·  '.join(parts)


def details(kind, item):
    def row(label_id, value):
        return '[B]%s[/B][CR]%s' % (lang(label_id), value if value else lang(32046))

    state_colour, state_label = STATES.get(item.get('state'), (COLOUR_MUTED, 32092))
    rows = [row(32038, coloured(lang(state_label), state_colour))]
    yes, no = lang(32043), lang(32044)
    if kind == 'mount':
        cifs = item.get('proto') == 'cifs'
        rows += [row(32020, lang(32040) if cifs else lang(32041)),
                 row(32022, item.get('server')),
                 row(32023 if cifs else 32024, item.get('remote')),
                 row(32025, item.get('local'))]
        if cifs:
            rows.append(row(32026, item.get('username') or lang(32048)))
        rows += [row(32029, item.get('vers') or lang(32045)),
                 row(32030, yes if item.get('readonly') else no)]
        if item.get('options'):
            rows.append(row(32031, item.get('options')))
        rows.append('[COLOR %s]%s.automount[/COLOR]' % (COLOUR_MUTED, item.get('unit', '')))
    else:
        smb = item.get('proto') == 'smb'
        rows += [row(32020, lang(32042) if smb else lang(32041)),
                 row(32032, item.get('path')),
                 row(32030, yes if item.get('readonly') else no)]
        if smb:
            rows.append(row(32033, yes if item.get('guest') else no))
            if not item.get('guest'):
                rows.append(row(32034, item.get('users')))
            if item.get('comment'):
                rows.append(row(32035, item.get('comment')))
        else:
            rows += [row(32036, item.get('clients')), row(32037, item.get('options'))]
    return '[CR][CR]'.join(rows)


class RemoteStorageWindow(xbmcgui.WindowXMLDialog):

    def __init__(self, xml_filename, script_path, default_skin='Default', default_res='1080i', **kwargs):
        super(RemoteStorageWindow, self).__init__(xmlFilename=xml_filename, scriptPath=script_path,
                                                  defaultSkin=default_skin, defaultRes=default_res)
        self.kind = None
        self.items = []
        self.selected = None
        self.entry_list = None
        self._initialised = False

    # ---------------------------------------------------------------- lifecycle

    def onInit(self):
        if self._initialised:
            return
        self._initialised = True
        self.entry_list = self.getControl(ENTRY_LIST)
        self.switch_tab('mount')
        self.setFocusId(TAB_MOUNTS)

    def onFocus(self, control_id):
        # tabs switch on focus, like a real tab bar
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
        elif control_id == BTN_EXIT:
            self.close()

    def onAction(self, action):
        action_id = action.getId()
        if action_id in CLOSE_ACTIONS:
            self.close()
        elif action_id in CONTEXT_ACTIONS and self.getFocusId() == ENTRY_LIST:
            position = self.entry_list.getSelectedPosition()
            if 0 <= position < len(self.items):
                if self.selected != position:
                    self.toggle_selection(position)
                choice = xbmcgui.Dialog().contextmenu([lang(32004), lang(32005)])
                if choice == 0:
                    self.open_editor(self.items[self.selected])
                elif choice == 1:
                    self.delete_selected()

    # ---------------------------------------------------------------- tabs & list

    def switch_tab(self, kind, force=False):
        if kind == self.kind and not force:
            return
        self.kind = kind
        HOME.setProperty(PROP + 'Tab', kind)
        HOME.setProperty(PROP + 'EmptyText', lang(32007 if kind == 'mount' else 32008))
        self.refresh()

    def refresh(self, keep_name=None):
        try:
            self.items = helper_client.call('list', {'kind': self.kind}).get('items', [])
        except helper_client.HelperError as error:
            self.items = []
            xbmcgui.Dialog().ok(lang(32083), str(error))

        self.selected = None
        listitems = []
        for index, item in enumerate(self.items):
            listitem = xbmcgui.ListItem(label=item.get('name', ''), label2=summary(self.kind, item),
                                        offscreen=True)
            colour, label_id = STATES.get(item.get('state'), (COLOUR_MUTED, 0))
            listitem.setProperty('state', coloured(lang(label_id), colour) if label_id else '')
            listitem.setProperty('details', details(self.kind, item))
            listitems.append(listitem)
            if keep_name and item.get('name') == keep_name:
                self.selected = index

        self.entry_list.reset()
        self.entry_list.addItems(listitems)
        if self.selected is not None:
            self.entry_list.getListItem(self.selected).select(True)
            self.entry_list.selectItem(self.selected)

        HOME.setProperty(PROP + 'Empty', '' if self.items else 'true')
        self.update_buttons()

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
        self.getControl(BTN_EDIT).setEnabled(enabled)
        self.getControl(BTN_DELETE).setEnabled(enabled)

    # ---------------------------------------------------------------- actions

    def open_editor(self, existing):
        editor = EditorDialog('RemoteStorageEditor_OSMC.xml', addon_path(), 'Default', '1080i',
                              kind=self.kind, existing=existing)
        editor.doModal()
        stored_name = editor.stored_name
        del editor
        if stored_name:
            self.refresh(keep_name=stored_name)

    def delete_selected(self):
        item = self.items[self.selected]
        name = item.get('name', '')
        heading = lang(32005)
        if not xbmcgui.Dialog().yesno(heading, lang(32079) % name, nolabel=lang(32011), yeslabel=lang(32005)):
            return
        if not yesno_default_no(heading, lang(32080) % name, nolabel=lang(32085), yeslabel=lang(32005)):
            return
        try:
            with Busy():
                reply = helper_client.call('delete', {'kind': self.kind, 'name': name})
        except helper_client.HelperError as error:
            xbmcgui.Dialog().ok(lang(32083), str(error))
            return
        show_warnings(lang(32081), reply.get('message'), reply.get('warnings'))
        self.refresh()


def open_main_window():
    window = RemoteStorageWindow('RemoteStorage_OSMC.xml', addon_path(), 'Default', '1080i')
    try:
        window.doModal()
    finally:
        del window
        for name in ('Tab', 'Empty', 'EmptyText'):
            HOME.clearProperty(PROP + name)
