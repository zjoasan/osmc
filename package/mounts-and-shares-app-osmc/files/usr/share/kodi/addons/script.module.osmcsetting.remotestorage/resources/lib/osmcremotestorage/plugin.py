# -*- coding: utf-8 -*-
"""
    Mounts and Shares as a My OSMC plugin folder:
        ?module=osmcremotestorage                                  Mounts, Shares
        ?module=osmcremotestorage&folder=mounts|shares             the entries of one kind
        ?module=osmcremotestorage&kind=mount|share&name=<name>     an entry: Mount now, Edit, Delete
        ?module=osmcremotestorage&action=new&kind=mount|share      a new mount or share
        ?module=osmcremotestorage&action=<action>&kind=..&name=..  mount, edit, delete

    Everything comes from the root helper, run by osmc-actiond (group "remotestorage").
    "Mount now" runs as a backend job behind a progress dialog, where Cancel leaves it
    running in the background (osmc-actiond then tells how it ended with a notification).
    Selecting an entry offers its actions; the context menu has them too. The settings
    service refreshes the folder while it shows when a mount or share changes elsewhere
    (watcher.py).

    SPDX-License-Identifier: GPL-2.0-or-later
"""

from osmccommon import osmc_actions, osmc_ui
from osmccommon.osmc_folder import FolderPlugin
from osmccommon.osmc_ui import common_lang, label, row

from .common import (ACTIVE_STATES, ADDON_ID, COLOUR_ERROR, GROUP, MODULE_ID, coloured, lang, refresh_folder,
                     show_result, state_label)
from .editor import EntryEditor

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
PROTO_LABELS = {'cifs': 'SMB', 'nfs': 'NFS', 'smb': 'Samba'}

# how long "Mount now" usually takes, for the progress bar between the helper's steps
EXPECTED_MOUNT_SECONDS = 10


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


def yes_no(value):
    return common_lang(osmc_ui.YES if value else osmc_ui.NO)


def details(kind, item):
    """ the plot: everything about an entry """
    rows = [row(lang(32038), state_label(item, coloured_text=True))]
    if item.get('error'):
        rows.append(row(lang(32039), coloured(item['error'], COLOUR_ERROR)))
    if kind == 'mount':
        cifs = item.get('proto') == 'cifs'
        rows += [row(lang(32020), lang(32040) if cifs else lang(32041)),
                 row(lang(32022), item.get('server')),
                 row(lang(32023 if cifs else 32024), item.get('remote')),
                 row(lang(32025), item.get('local'))]
        if cifs:
            rows.append(row(lang(32026), item.get('username') or lang(32048)))
        rows += [row(lang(32029), item.get('vers') or lang(32045)),
                 row(lang(32030), yes_no(item.get('readonly')))]
        if item.get('options'):
            rows.append(row(lang(32031), item.get('options')))
    else:
        smb = item.get('proto') == 'smb'
        rows += [row(lang(32020), lang(32042) if smb else lang(32041)),
                 row(lang(32032), item.get('path')),
                 row(lang(32030), yes_no(item.get('readonly')))]
        if smb:
            rows.append(row(lang(32033), yes_no(item.get('guest'))))
            if not item.get('guest'):
                rows.append(row(lang(32034), item.get('users')))
            if item.get('comment'):
                rows.append(row(lang(32035), item.get('comment')))
        else:
            rows += [row(lang(32036), item.get('clients')), row(lang(32037), item.get('options'))]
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


class RemoteStoragePlugin(FolderPlugin):
    ADDON_ID = ADDON_ID
    MODULE_ID = MODULE_ID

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

    def listing(self, kind):
        """ The helper's list reply for a kind (items and tools), or None (shown why) """
        return self.call(GROUP, 'list', {'kind': kind}, timeout=90)

    def find(self, kind, name):
        """ (entry, tools) of a stored mount or share; entry is None when it is gone """
        reply = self.listing(kind)
        if reply is None:
            return None, {}
        entry = next(iter(i for i in reply.get('items', []) if i.get('name') == name), None)
        return entry, reply.get('tools') or {}

    @staticmethod
    def actions(kind, item):
        """ (label, action) for an entry, as menu and context menu """
        actions = []
        if kind == 'mount' and item.get('state') != 'mounted':
            actions.append((lang(32016), 'mount'))
        actions += [(lang(32004), 'edit'), (lang(32005), 'delete')]
        return actions

    # ---- the folders ---------------------------------------------------------------------

    def list_root(self):
        items = []
        for kind in KINDS:
            reply = self.listing(kind)
            if reply is None:
                self.end_directory(None, lang(32000))
                return
            text = label(lang(FOLDER_LABELS[kind]), *counts(kind, reply.get('items', [])))
            items.append(self.entry_item(text, {'folder': FOLDER_OF[kind]}, folder=True,
                                         plot=lang(FOLDER_HINTS[kind])))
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
            # a stable path per entry, so focus stays put when the folder refreshes
            items.append(self.entry_item(
                label(name, state), {'kind': kind, 'name': name}, second=summary(kind, item),
                plot=details(kind, item), selected=item.get('state') in ACTIVE_STATES,
                context=self.context_menu(self.actions(kind, item), kind=kind, name=name)))

        items.append(self.entry_item('%s…' % lang(NEW_LABELS[kind]), {'action': 'new', 'kind': kind},
                                     plot=lang(NEW_HINTS[kind])))
        self.end_directory(items, lang(FOLDER_LABELS[kind]))

    def entry_menu(self, kind, name):
        item, _ = self.find(kind, name)
        if item is None:
            refresh_folder()
            return
        choice = self.choose(name, self.actions(kind, item))
        if choice:
            self.do_action(choice, kind, name)

    # ---- actions -------------------------------------------------------------------------

    def do_action(self, action, kind, name):
        if kind not in KINDS:
            return

        if action == 'new':
            reply = self.listing(kind)
            if reply is not None and EntryEditor(kind, tools=reply.get('tools')).edit():
                refresh_folder()
            return

        item, tools = self.find(kind, name)
        if item is None:
            refresh_folder()
            return

        if action == 'mount' and kind == 'mount':
            self.mount_now(name)
        elif action == 'edit':
            if not EntryEditor(kind, item, tools).edit():
                return
        elif action == 'delete':
            if not self.delete(kind, name):
                return
        else:
            return
        refresh_folder()

    @staticmethod
    def mount_now(name):
        """ A job behind a progress dialog; Cancel leaves it running in the background """
        reply = osmc_actions.run_job(lang(32000), GROUP, 'mount', {'name': name}, message=lang(32113) % name,
                                     expected=EXPECTED_MOUNT_SECONDS, show_success=False)
        if reply is not None:
            show_result(lang(32000), reply.get('message'), reply.get('warnings'))

    def delete(self, kind, name):
        heading = lang(32005)
        if not osmc_ui.confirm(heading, lang(32079) % name, yeslabel=heading, nolabel=lang(32085),
                               twice=lang(32080 if kind == 'mount' else 32097) % name):
            return False
        reply = self.call(GROUP, 'delete', {'kind': kind, 'name': name}, timeout=150, busy=True)
        if reply is None:
            return False
        show_result(lang(32081), reply.get('message'), reply.get('warnings'))
        return True


def run(handle, params):
    RemoteStoragePlugin.entry(handle, params)
