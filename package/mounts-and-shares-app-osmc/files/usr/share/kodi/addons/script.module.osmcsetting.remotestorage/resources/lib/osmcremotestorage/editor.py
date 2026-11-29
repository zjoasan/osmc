# -*- coding: utf-8 -*-
"""
    Editor for a mount or a share, built from Kodi's own dialogs.

    A select list with one row per setting (the value on the row, a hint below it),
    then Check and Store. OK on a row edits it with the fitting Kodi input (keyboard,
    hidden keyboard, select, toggle or folder browser). Rows that do not apply are left
    out: Password and Domain need a Username, Allowed users is unused with Guest access.

    Check asks the helper to validate and test the settings without changing anything
    (a test mount for mounts, Samba's own check for shares). Store writes them; settings
    that have not passed a check are stored only after a question.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import json
import re

import xbmc
import xbmcgui

from . import helper_client
from .common import (COLOUR_ERROR, COLOUR_MUTED, COLOUR_OK, COLOUR_WARN, Busy, coloured, lang,
                     show_result, yesno_default_no)

CHOICE, TEXT, PASSWORD, BOOL, FOLDER, REMOTE = range(6)

HEADINGS = {('mount', False): 32012, ('mount', True): 32013,
            ('share', False): 32014, ('share', True): 32015}

# what a type needs when it is not installed: the package, or a string id
NEEDS = {'cifs': 'cifs-utils', 'nfs-mount': 'nfs-common', 'smb': 32105, 'nfs-share': 'nfs-kernel-server'}

CIFS_VERSIONS = [('', 32045), ('3.1.1', '3.1.1'), ('3.0', '3.0'), ('2.1', '2.1'), ('2.0', '2.0'),
                 ('1.0', '1.0')]
NFS_VERSIONS = [('4', '4'), ('4.2', '4.2'), ('4.1', '4.1'), ('3', '3')]


class Field(object):
    __slots__ = ('key', 'label', 'hint', 'kind', 'required', 'choices')

    def __init__(self, key, label, hint=0, kind=TEXT, required=False, choices=None):
        self.key = key
        self.label = label
        self.hint = hint
        self.kind = kind
        self.required = required
        self.choices = choices or []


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


class Editor(object):
    """Run with edit(); returns the stored name, or None if nothing was stored.

    kind      'mount' or 'share'
    existing  the helper's entry when editing, None for a new one
    tools     the helper's 'tools' from the folder listing: which types are installed
    """

    def __init__(self, kind, existing=None, tools=None):
        self.dialog = xbmcgui.Dialog()
        self.kind = kind
        self.existing = existing or {}
        self.original = existing.get('name') if existing else None
        self.tools = tools or {}
        self.heading = lang(HEADINGS[(kind, bool(self.original))])

        self.values = defaults(kind)
        if existing:
            for key in self.values:
                if existing.get(key) is not None:
                    self.values[key] = existing[key]
            if kind == 'mount':
                self.values['password'] = None  # None = keep the stored password
        self.initial = json.dumps(self.values, sort_keys=True)

        self.fields = []
        self.passed_check = None
        self.status = (lang(32073), COLOUR_MUTED)  # Not checked yet.

    # ---------------------------------------------------------------- the list

    def rows(self):
        self.fields = fields_for(self.kind, self.values)
        rows = []
        for field in self.fields:
            rows.append(xbmcgui.ListItem('%s:  %s' % (self.field_label(field), self.display(field)),
                                         lang(field.hint) if field.hint else '', offscreen=True))
        rows.append(xbmcgui.ListItem('[B]%s[/B]' % lang(32009), coloured(*self.status), offscreen=True))
        rows.append(xbmcgui.ListItem('[B]%s[/B]' % lang(32010), lang(32099), offscreen=True))
        return rows

    def edit(self):
        position = 0
        while True:
            rows = self.rows()
            choice = self.dialog.select(self.heading, rows, preselect=min(position, len(rows) - 1),
                                        useDetails=True)
            if choice < 0:
                if not self.dirty() or yesno_default_no(self.heading, lang(32096),
                                                        nolabel=lang(32108), yeslabel=lang(32107)):
                    return None
                continue
            position = choice
            if choice < len(self.fields):
                key = self.fields[choice].key
                self.edit_field(self.fields[choice])
                # rows may come or go (Type, Username, Guest access): stay on the same setting
                keys = [field.key for field in fields_for(self.kind, self.values)]
                position = keys.index(key) if key in keys else choice
            elif choice == len(self.fields):
                self.do_check()
            else:
                stored_name = self.do_store()
                if stored_name:
                    return stored_name

    def dirty(self):
        return json.dumps(self.values, sort_keys=True) != self.initial

    # ---------------------------------------------------------------- display

    @staticmethod
    def field_label(field):
        return lang(field.label) + (' *' if field.required else '')

    @staticmethod
    def choice_label(choice):
        return lang(choice[1]) if isinstance(choice[1], int) else choice[1]

    def missing_tool(self, proto):
        """What has to be installed for a type, or None when it is there (or not known)."""
        if self.tools.get(proto, True):
            return None
        need = NEEDS['nfs-' + self.kind] if proto == 'nfs' else NEEDS.get(proto)
        return lang(need) if isinstance(need, int) else need

    def display(self, field):
        value = self.values.get(field.key)
        if field.kind == CHOICE:
            text = next(iter(self.choice_label(c) for c in field.choices if c[0] == value), str(value))
            if field.key == 'proto':
                need = self.missing_tool(value)
                if need:
                    text += '  ' + coloured(lang(32104) % need, COLOUR_WARN)
            return text
        if field.kind == BOOL:
            return lang(32043) if value else lang(32044)
        if field.kind == PASSWORD:
            if value is None:
                stored = self.existing.get('has_password')
                return coloured(lang(32047) if stored else lang(32046), COLOUR_MUTED)
            return '********' if value else coloured(lang(32046), COLOUR_MUTED)
        if value:
            return value
        return coloured(lang(32049), COLOUR_ERROR) if field.required else coloured(lang(32046), COLOUR_MUTED)

    def changed(self):
        """A value changed: an earlier check no longer counts."""
        self.passed_check = None
        self.status = (lang(32073), COLOUR_MUTED)

    # ---------------------------------------------------------------- editing

    @staticmethod
    def keyboard(field, current, hidden=False):
        keyboard = xbmc.Keyboard(current or '', lang(field.label), hidden)
        keyboard.doModal()
        if not keyboard.isConfirmed():
            return None
        text = keyboard.getText()
        return text if hidden else text.strip()

    def edit_field(self, field):
        current = self.values.get(field.key)

        if field.kind == CHOICE:
            values = [choice[0] for choice in field.choices]
            labels = [self.choice_label(choice) for choice in field.choices]
            selection = self.dialog.select(lang(field.label), labels,
                                           preselect=values.index(current) if current in values else 0)
            if selection < 0:
                return
            new = values[selection]
            if field.key == 'proto' and new != current and self.kind == 'mount':
                self.values['vers'] = '' if new == 'cifs' else '4'
        elif field.kind == BOOL:
            new = not current
        elif field.kind == PASSWORD:
            new = self.keyboard(field, '', hidden=True)
        elif field.kind == FOLDER:
            new = self.pick_folder(field, current)
        elif field.kind == REMOTE:
            new = self.pick_remote(field, current)
        else:
            new = self.keyboard(field, current)

        if new is None or new == current:
            return
        if field.key == 'name' and self.kind == 'mount':
            # keep the mount point following the name while it is still the default
            local = self.values.get('local') or ''
            if not local or local == '/mnt/' + slug(current):
                self.values['local'] = '/mnt/' + slug(new) if slug(new) else ''
        self.values[field.key] = new
        self.changed()

    def pick_folder(self, field, current):
        choice = self.dialog.select(lang(field.label), [lang(32070), lang(32071)])
        if choice == 0:
            start = (current or '/').rstrip('/') + '/'
            result = self.dialog.browse(0, lang(field.label), 'local', '', False, False, start)
            if not result or result == start:
                return None
            return result.rstrip('/') or '/'
        if choice == 1:
            return self.keyboard(field, current)
        return None

    def can_browse_server(self):
        tool = 'smbclient' if self.values['proto'] == 'cifs' else 'showmount'
        return self.tools.get(tool, True)

    def pick_remote(self, field, current):
        if not self.can_browse_server():
            return self.keyboard(field, current)
        choice = self.dialog.select(lang(field.label), [lang(32072), lang(32071)])
        if choice == 1:
            return self.keyboard(field, current)
        if choice != 0:
            return None
        if not self.values.get('server'):
            self.dialog.ok(lang(field.label), lang(32088))
            return None
        request = {'proto': self.values['proto'], 'server': self.values['server'],
                   'username': self.values.get('username', ''), 'domain': self.values.get('domain', ''),
                   'password': self.values.get('password'), 'original': self.original}
        try:
            with Busy():
                items = helper_client.call('discover', request, timeout=40).get('items', [])
        except helper_client.HelperError as error:
            self.dialog.ok(lang(32083), str(error))
            return self.keyboard(field, current)
        if not items:
            self.dialog.ok(lang(field.label), lang(32095))
            return self.keyboard(field, current)
        heading = lang(32086 if self.values['proto'] == 'cifs' else 32087)
        selection = self.dialog.select(heading, [item.get('label', item.get('value')) for item in items])
        return items[selection]['value'] if selection >= 0 else None

    # ---------------------------------------------------------------- check / store

    def payload(self):
        item = dict((field.key, self.values.get(field.key)) for field in fields_for(self.kind, self.values))
        if self.kind == 'mount' and self.values['proto'] == 'cifs' and not self.values.get('username'):
            item.update(password='', domain='')  # guest: nothing to keep
        return {'kind': self.kind, 'original': self.original, 'item': item}

    def snapshot(self):
        return json.dumps(self.payload(), sort_keys=True)

    def missing_fields(self):
        return [lang(field.label) for field in fields_for(self.kind, self.values)
                if field.required and not self.values.get(field.key)]

    def do_check(self):
        missing = self.missing_fields()
        if missing:
            self.status = (lang(32082) % ', '.join(missing), COLOUR_ERROR)
            self.dialog.ok(lang(32009), self.status[0])
            return
        try:
            with Busy():
                reply = helper_client.call('check', self.payload(), timeout=90)
        except helper_client.HelperError as error:
            self.passed_check = None
            self.status = ('%s: %s' % (lang(32076), error), COLOUR_ERROR)
            self.dialog.ok(lang(32076), str(error))
            return
        self.passed_check = self.snapshot()
        warnings = reply.get('warnings') or []
        self.status = ('%s: %s' % (lang(32075), reply.get('message', '')),
                       COLOUR_WARN if warnings else COLOUR_OK)
        show_result(lang(32075), reply.get('message', ''), warnings)

    def do_store(self):
        """Stores the settings; returns the name, or None if nothing was stored."""
        missing = self.missing_fields()
        if missing:
            self.dialog.ok(lang(32083), lang(32082) % ', '.join(missing))
            return None
        if self.passed_check != self.snapshot():
            if not self.dialog.yesno(lang(32010), lang(32077)):
                return None
        try:
            with Busy():
                reply = helper_client.call('store', self.payload(), timeout=180)
        except helper_client.HelperError as error:
            self.status = ('%s: %s' % (lang(32083), error), COLOUR_ERROR)
            self.dialog.ok(lang(32083), str(error))
            return None
        show_result(lang(32078), reply.get('message'), reply.get('warnings'))
        return reply.get('name') or self.values.get('name')
