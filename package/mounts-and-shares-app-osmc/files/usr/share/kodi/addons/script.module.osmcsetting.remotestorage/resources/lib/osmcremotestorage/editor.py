# -*- coding: utf-8 -*-
"""
    Editor for a mount or a share, on the app.osmc core's FieldEditor (a select list with
    one row per setting and its hint, then Check and Store, built from Kodi's own dialogs;
    leaving with unsaved changes asks first). What is the app's own stays here:

      - the rows follow the values: Password and Domain need a Username, Allowed users is
        unused with Guest access, NFS has neither;
      - the Type row says what a type needs when its tools are missing ("needs nfs-common");
      - Share and Export path can be chosen from the server's list (Browse server…);
      - the mount point follows the name while it is still the default, and changing the
        type of a mount picks that type's default protocol version;
      - a guest SMB mount sends an empty password and domain, so nothing stored is kept.

    Check tests without changing anything (a test mount for mounts, Samba's own check for
    shares); Store writes the settings and mounts or shares at once. Both go to the root
    helper through osmc-actiond (group "remotestorage") as {"kind", "original", "item"}.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import re

import xbmc

from osmccommon import osmc_actions, osmc_ui
from osmccommon.osmc_editor import BOOL, CHOICE, FOLDER, PASSWORD, TEXT, Field, FieldEditor

from .common import COLOUR_WARN, GROUP, Busy, coloured, lang

# the app's own kind of row: a share or export on the server, typed in or chosen from the
# server's list
REMOTE = 'remote'

HEADINGS = {('mount', False): 32012, ('mount', True): 32013,
            ('share', False): 32014, ('share', True): 32015}

# what a type needs when it is not installed: the package, or a string id
NEEDS = {'cifs': 'cifs-utils', 'nfs-mount': 'nfs-common', 'smb': 32105, 'nfs-share': 'nfs-kernel-server'}

CIFS_VERSIONS = [('', 32045), ('3.1.1', '3.1.1'), ('3.0', '3.0'), ('2.1', '2.1'), ('2.0', '2.0'),
                 ('1.0', '1.0')]
NFS_VERSIONS = [('4', '4'), ('4.2', '4.2'), ('4.1', '4.1'), ('3', '3')]


def fields_for(kind, values):
    """The rows for the current values: changing Type, Username or Guest access changes them."""
    if kind == 'mount':
        cifs = values['proto'] == 'cifs'
        fields = [
            Field('proto', 32020, 32068, CHOICE, True, [('cifs', 32040), ('nfs', 32041)]),
            Field('name', 32021, 32050, TEXT, True),
            Field('server', 32022, 32051, TEXT, True),
            Field('remote', 32023 if cifs else 32024, 32052 if cifs else 32053, REMOTE, True),
            Field('local', 32025, 32054, TEXT, True),
        ]
        if cifs:
            fields.append(Field('username', 32026, 32055))
            if values.get('username'):
                fields += [Field('password', 32027, 32056, PASSWORD),
                           Field('domain', 32028, 32057)]
            fields.append(Field('vers', 32029, 32058, CHOICE, False, CIFS_VERSIONS))
        else:
            fields.append(Field('vers', 32029, 32058, CHOICE, False, NFS_VERSIONS))
        fields += [Field('readonly', 32030, 32066, BOOL), Field('options', 32031, 32059)]
        return fields

    smb = values['proto'] == 'smb'
    fields = [
        Field('proto', 32020, 32069, CHOICE, True, [('smb', 32042), ('nfs', 32041)]),
        Field('name', 32021, 32067, TEXT, True),
        Field('path', 32032, 32060, FOLDER, True),
        Field('readonly', 32030, 32066, BOOL),
    ]
    if smb:
        fields.append(Field('guest', 32033, 32061, BOOL))
        if not values.get('guest'):
            fields.append(Field('users', 32034, 32062))
        fields.append(Field('comment', 32035, 32063))
    else:
        fields += [Field('clients', 32036, 32064, TEXT, True),
                   Field('options', 32037, 32065)]
    return fields


def guess_subnet():
    address = xbmc.getIPAddress() or ''
    match = re.match(r'^(\d+\.\d+\.\d+)\.\d+$', address)
    return '%s.0/24' % match.group(1) if match else ''


def defaults(kind):
    if kind == 'mount':
        return {'proto': 'cifs', 'name': '', 'server': '', 'remote': '', 'local': '',
                'username': '', 'password': '', 'domain': '', 'vers': '', 'readonly': False,
                'options': ''}
    return {'proto': 'smb', 'name': '', 'path': '', 'readonly': False, 'guest': False,
            'users': 'osmc', 'comment': '', 'clients': guess_subnet(),
            'options': 'sync,no_subtree_check'}


def slug(text):
    return re.sub(r'[^a-z0-9_-]+', '-', (text or '').lower()).strip('-')


class EntryEditor(FieldEditor):
    """Run with edit(); returns the stored name, or None if nothing was stored.

    kind      'mount' or 'share'
    existing  the helper's entry when editing, None for a new one
    tools     the helper's 'tools' from the folder listing: which types are installed
    """

    GROUP = GROUP
    CHECK_TIMEOUT = 90
    STORE_TIMEOUT = 240

    def __init__(self, kind, existing=None, tools=None):
        # the helper never sends a stored SMB password back: None keeps it (has_password)
        self.SECRETS = ('password',) if kind == 'mount' else ()
        self.tools = tools or {}
        heading = lang(HEADINGS[(kind, bool(existing and existing.get('name')))])
        super(EntryEditor, self).__init__(heading, lang, defaults(kind), existing, kind=kind)

    def fields(self):
        return fields_for(self.kind, self.values)

    # ---------------------------------------------------------------- display

    def missing_tool(self, proto):
        """What has to be installed for a type, or None when it is there (or not known)."""
        if self.tools.get(proto, True):
            return None
        need = NEEDS['nfs-' + self.kind] if proto == 'nfs' else NEEDS.get(proto)
        return lang(need) if isinstance(need, int) else need

    def display(self, field):
        text = super(EntryEditor, self).display(field)
        if field.key == 'proto':
            need = self.missing_tool(self.values.get('proto'))
            if need:
                text += '  ' + coloured(lang(32104) % need, COLOUR_WARN)
        return text

    # ---------------------------------------------------------------- editing

    def changed(self, key, old, new):
        if self.kind == 'mount' and key == 'proto':
            self.values['vers'] = '' if new == 'cifs' else '4'
        elif self.kind == 'mount' and key == 'name':
            # the mount point follows the name while it is still the default
            local = self.values.get('local') or ''
            if not local or local == '/mnt/' + slug(old):
                self.values['local'] = '/mnt/' + slug(new) if slug(new) else ''
        super(EntryEditor, self).changed(key, old, new)

    def edit_field(self, field):
        if field.kind != REMOTE:
            super(EntryEditor, self).edit_field(field)
            return
        current = self.values.get(field.key)
        new = self.pick_remote(field, current)
        if new is None or new == current:
            return
        self.values[field.key] = new
        self.changed(field.key, current, new)

    def can_browse_server(self):
        tool = 'smbclient' if self.values['proto'] == 'cifs' else 'showmount'
        return self.tools.get(tool, True)

    def pick_remote(self, field, current):
        heading = self.text(field.label)
        if not self.can_browse_server():
            return osmc_ui.keyboard(heading, current)
        choice = osmc_ui.choose(heading, [(lang(32072), 'browse'),
                                          (osmc_ui.common_lang(osmc_ui.TYPE_IT_IN), 'type')])
        if choice == 'type':
            return osmc_ui.keyboard(heading, current)
        if choice != 'browse':
            return None
        if not self.values.get('server'):
            self.dialog.ok(heading, lang(32088))
            return None
        request = {'proto': self.values['proto'], 'server': self.values['server'],
                   'username': self.values.get('username', ''), 'domain': self.values.get('domain', ''),
                   'password': self.values.get('password'), 'original': self.original}
        try:
            with Busy():
                items = osmc_actions.call(GROUP, 'discover', request, timeout=40).get('items', [])
        except osmc_actions.ActionError as error:
            osmc_ui.show_error(osmc_ui.common_lang(osmc_ui.ERROR), error)
            return osmc_ui.keyboard(heading, current)
        if not items:
            self.dialog.ok(heading, lang(32095))
            return osmc_ui.keyboard(heading, current)
        return osmc_ui.choose(lang(32086 if self.values['proto'] == 'cifs' else 32087),
                              [(item.get('label') or item.get('value'), item.get('value')) for item in items])

    # ---------------------------------------------------------------- check / store

    def payload(self):
        payload = super(EntryEditor, self).payload()
        if self.kind == 'mount' and self.values['proto'] == 'cifs' and not self.values.get('username'):
            payload['item'].update(password='', domain='')  # guest: nothing stored to keep
        return payload
