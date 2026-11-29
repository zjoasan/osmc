# -*- coding: utf-8 -*-
"""
    Mounts and Shares as a My OSMC plugin folder:
        ?module=osmcremotestorage                                  Mounts, Shares
        ?module=osmcremotestorage&folder=mounts|shares             the entries of one kind
        ?module=osmcremotestorage&kind=mount|share&name=<name>     an entry: Mount now, Edit, Delete
        ?module=osmcremotestorage&action=new&kind=mount|share      a new mount or share
        ?module=osmcremotestorage&action=<action>&kind=..&name=..  mount, edit, delete

    Everything comes from the root helper (helper_client). Selecting an entry offers its
    actions; the context menu has them too. The settings service refreshes the folder
    while it shows when a mount or share changes elsewhere (watcher.py).

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import traceback
from urllib.parse import urlencode

import xbmc
import xbmcgui
import xbmcplugin

from . import helper_client
from .common import (ADDON_ID, BASE_URL, COLOUR_ERROR, ICON, MODULE_ID, Busy, coloured, lang,
                     refresh_folder, show_result, state_label, yesno_default_no)
from .editor import Editor

KINDS = ('mount', 'share')
FOLDERS = {'mounts': 'mount', 'shares': 'share'}
FOLDER_OF = dict((kind, folder) for folder, kind in FOLDERS.items())

FOLDER_LABELS = {'mount': 32001, 'share': 32002}
FOLDER_HINTS = {'mount': 32111, 'share': 32112}
NEW_LABELS = {'mount': 32003, 'share': 32006}
NEW_HINTS = {'mount': 32007, 'share': 32008}

# root folder: which states are counted, and how ("%d mounted"), in this order
COUNTS = {
    'mount': [('mounted', 32018), ('ready', 32102), ('failed', 32019), ('disabled', 32103)],
    'share': [('shared', 32074), ('inactive', 32101)],
}
ACTIVE_STATES = ('mounted', 'shared')
PROTO_LABELS = {'cifs': 'SMB', 'nfs': 'NFS', 'smb': 'Samba'}


def url(**params):
    return '%s?%s' % (BASE_URL, urlencode(dict(module=MODULE_ID, **params)))


def label(name, *details):
    """ 'name  •  detail  •  detail', the way the other My OSMC folders show it """
    details = [d for d in details if d]
    if not details:
        return name
    return '%s  [LIGHT]•  %s[/LIGHT]' % (name, '  •  '.join(details))


# ---------------------------------------------------------------- texts for mounts and shares

def mount_remote(item):
    if item.get('proto') == 'cifs':
        return '//%s/%s' % (item.get('server', ''), item.get('remote', ''))
    return '%s:%s' % (item.get('server', ''), item.get('remote', ''))


def summary(kind, item):
    """ label2: what identifies the entry besides its name """
    proto = PROTO_LABELS.get(item.get('proto'), '?')
    if kind == 'mount':
        parts = [proto, mount_remote(item), item.get('local', '')]
    else:
        parts = [proto, item.get('path', '')]
    if item.get('readonly'):
        parts.append(lang(32098))
    return '  ·  '.join(p for p in parts if p)


def row(label_id, value):
    return '[B]%s[/B][CR]%s' % (lang(label_id), value if value else lang(32046))


def details(kind, item):
    """ the plot: everything about an entry """
    yes, no = lang(32043), lang(32044)
    rows = [row(32038, state_label(item, coloured_text=True))]
    if item.get('error'):
        rows.append(row(32039, coloured(item['error'], COLOUR_ERROR)))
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


def counts(kind, items):
    """ '2 mounted', '1 failed': the details of Mounts and Shares in the root folder """
    parts = []
    for state, string_id in COUNTS[kind]:
        number = len([item for item in items if item.get('state') == state])
        if number:
            text = lang(string_id) % number
            parts.append(coloured(text, COLOUR_ERROR) if state == 'failed' else text)
    return parts


class RemoteStoragePlugin(object):

    def __init__(self, handle, params):
        self.handle = handle
        self.params = params
        self.dialog = xbmcgui.Dialog()

    def run(self):
        params = self.params
        if 'action' in params:
            self.do_action(params['action'], params.get('kind'), params.get('name'))
        elif params.get('kind') in KINDS and 'name' in params:
            self.entry_menu(params['kind'], params['name'])
        elif params.get('folder') in FOLDERS:
            self.list_entries(FOLDERS[params['folder']])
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

    def listing(self, kind):
        """ The helper's list reply for a kind (items and tools), or None """
        return self.call('list', {'kind': kind})

    def find(self, kind, name):
        """ (entry, tools) of a stored mount or share; entry is None when it is gone """
        reply = self.listing(kind)
        if reply is None:
            return None, {}
        entry = next(iter(i for i in reply.get('items', []) if i.get('name') == name), None)
        return entry, reply.get('tools') or {}

    def end_directory(self, items, category):
        if items is None:
            xbmcplugin.endOfDirectory(self.handle, succeeded=False)
            return
        xbmcplugin.setPluginCategory(self.handle, category)
        xbmcplugin.addDirectoryItems(self.handle, items, len(items))
        xbmcplugin.endOfDirectory(self.handle, succeeded=True, cacheToDisc=False)

    @staticmethod
    def list_item(text, second='', plot='', selected=False):
        list_item = xbmcgui.ListItem(text, second, offscreen=True)
        list_item.setArt({'icon': ICON, 'thumb': ICON})
        if plot:
            list_item.getVideoInfoTag().setPlot(plot)
            list_item.setProperty('description', plot)
        if selected:
            list_item.select(True)  # skins draw it in their selected colour
        return list_item

    @staticmethod
    def actions(kind, item):
        """ (label, action) for an entry, as menu and context menu """
        actions = []
        if kind == 'mount' and item.get('state') != 'mounted':
            actions.append((lang(32016), 'mount'))
        actions += [(lang(32004), 'edit'), (lang(32005), 'delete')]
        return actions

    def context_menu(self, kind, item):
        return [(text, 'RunPlugin(%s)' % url(action=action, kind=kind, name=item.get('name', '')))
                for text, action in self.actions(kind, item)]

    # ---- the folders ---------------------------------------------------------------------

    def list_root(self):
        items = []
        for kind in KINDS:
            reply = self.listing(kind)
            if reply is None:
                self.end_directory(None, lang(32000))
                return
            text = label(lang(FOLDER_LABELS[kind]), *counts(kind, reply.get('items', [])))
            list_item = self.list_item(text, plot=lang(FOLDER_HINTS[kind]))
            items.append((url(folder=FOLDER_OF[kind]), list_item, True))
        self.end_directory(items, lang(32000))

    def list_entries(self, kind):
        reply = self.listing(kind)
        if reply is None:
            self.end_directory(None, lang(FOLDER_LABELS[kind]))
            return

        items = []
        for item in reply.get('items', []):
            name = item.get('name', '')
            state = state_label(item, coloured_text=item.get('state') == 'failed')
            list_item = self.list_item(label(name, state), summary(kind, item), details(kind, item),
                                       selected=item.get('state') in ACTIVE_STATES)
            list_item.addContextMenuItems(self.context_menu(kind, item))
            # a stable path per entry, so focus stays put when the folder refreshes
            items.append((url(kind=kind, name=name), list_item, False))

        new_item = self.list_item('%s…' % lang(NEW_LABELS[kind]), plot=lang(NEW_HINTS[kind]))
        items.append((url(action='new', kind=kind), new_item, False))
        self.end_directory(items, lang(FOLDER_LABELS[kind]))

    def entry_menu(self, kind, name):
        item, _ = self.find(kind, name)
        if item is None:
            refresh_folder()
            return
        actions = self.actions(kind, item)
        choice = self.dialog.select(name, [text for text, _ in actions])
        if choice >= 0:
            self.do_action(actions[choice][1], kind, name)

    # ---- actions -------------------------------------------------------------------------

    def do_action(self, action, kind, name):
        if kind not in KINDS:
            return

        if action == 'new':
            reply = self.listing(kind)
            if reply is not None and Editor(kind, tools=reply.get('tools')).edit():
                refresh_folder()
            return

        item, tools = self.find(kind, name)
        if item is None:
            refresh_folder()
            return

        if action == 'mount' and kind == 'mount':
            reply = self.call('mount', {'name': name}, timeout=90, busy=True)
            if reply is not None:
                show_result(lang(32000), reply.get('message'), reply.get('warnings'))
        elif action == 'edit':
            if not Editor(kind, item, tools).edit():
                return
        elif action == 'delete':
            if not self.delete(kind, name):
                return
        else:
            return
        refresh_folder()

    def delete(self, kind, name):
        heading = lang(32005)
        if not self.dialog.yesno(heading, lang(32079) % name, nolabel=lang(32011), yeslabel=lang(32005)):
            return False
        if not yesno_default_no(heading, lang(32080 if kind == 'mount' else 32097) % name,
                                nolabel=lang(32085), yeslabel=lang(32005)):
            return False
        reply = self.call('delete', {'kind': kind, 'name': name}, timeout=90, busy=True)
        if reply is None:
            return False
        show_result(lang(32081), reply.get('message'), reply.get('warnings'))
        return True


def run(handle, params):
    try:
        RemoteStoragePlugin(handle, params).run()
    except Exception as error:
        # say what went wrong instead of leaving an empty folder; the traceback is in kodi.log
        xbmc.log('[%s] %s' % (ADDON_ID, traceback.format_exc()), xbmc.LOGERROR)
        xbmcgui.Dialog().ok(lang(32000), '%s:[CR]%s' % (lang(32083), error))
        if handle >= 0:  # a folder Kodi is waiting for
            xbmcplugin.endOfDirectory(handle, succeeded=False)
