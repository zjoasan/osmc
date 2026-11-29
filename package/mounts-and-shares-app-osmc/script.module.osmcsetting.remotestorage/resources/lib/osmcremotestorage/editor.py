# -*- coding: utf-8 -*-
"""
    Editor dialog for a mount or a share.

    The fields are rows of a list (label left, value right). OK on a row edits it
    with the right Kodi input (keyboard, hidden keyboard, select, toggle or folder
    browser). Check asks the helper to validate and test the settings without
    changing anything; Store writes them. Storing settings that have not passed
    a check asks for confirmation first.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import json
import re

import xbmc
import xbmcgui

from . import helper_client
from .common import (CLOSE_ACTIONS, COLOUR_ERROR, COLOUR_MUTED, COLOUR_OK, Busy, coloured, lang,
                     show_warnings)

HEADING = 1
ROWS = 300
BTN_CHECK = 401
BTN_STORE = 402
BTN_CANCEL = 403
STATUS = 450

CHOICE, TEXT, PASSWORD, BOOL, FOLDER, REMOTE = range(6)


class Field(object):
    __slots__ = ('key', 'label', 'hint', 'kind', 'required', 'choices')

    def __init__(self, key, label, hint=0, kind=TEXT, required=False, choices=None):
        self.key = key
        self.label = label
        self.hint = hint
        self.kind = kind
        self.required = required
        self.choices = choices or []


def fields_for(kind, proto):
    if kind == 'mount':
        cifs = proto == 'cifs'
        fields = [
            Field('proto', 32020, 0, CHOICE, True, [('cifs', 32040), ('nfs', 32041)]),
            Field('name', 32021, 32050, TEXT, True),
            Field('server', 32022, 32051, TEXT, True),
            Field('remote', 32023 if cifs else 32024, 32052 if cifs else 32053, REMOTE, True),
            Field('local', 32025, 32054, TEXT, True),
        ]
        if cifs:
            fields += [
                Field('username', 32026, 32055),
                Field('password', 32027, 32056, PASSWORD),
                Field('domain', 32028, 32057),
                Field('vers', 32029, 32058, CHOICE, False,
                      [('', 32045), ('3.1.1', '3.1.1'), ('3.0', '3.0'), ('2.1', '2.1'),
                       ('2.0', '2.0'), ('1.0', '1.0')]),
            ]
        else:
            fields.append(Field('vers', 32029, 32058, CHOICE, False,
                                [('4', '4'), ('4.2', '4.2'), ('4.1', '4.1'), ('3', '3')]))
        fields += [Field('readonly', 32030, 32066, BOOL), Field('options', 32031, 32059)]
        return fields

    smb = proto == 'smb'
    fields = [
        Field('proto', 32020, 0, CHOICE, True, [('smb', 32042), ('nfs', 32041)]),
        Field('name', 32021, 32067, TEXT, True),
        Field('path', 32032, 32060, FOLDER, True),
        Field('readonly', 32030, 32066, BOOL),
    ]
    if smb:
        fields += [Field('guest', 32033, 32061, BOOL),
                   Field('users', 32034, 32062),
                   Field('comment', 32035, 32063)]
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


class EditorDialog(xbmcgui.WindowXMLDialog):

    def __init__(self, xml_filename, script_path, default_skin='Default', default_res='1080i', **kwargs):
        super(EditorDialog, self).__init__(xmlFilename=xml_filename, scriptPath=script_path,
                                           defaultSkin=default_skin, defaultRes=default_res)
        self.kind = kwargs.get('kind', 'mount')
        existing = kwargs.get('existing')
        self.original = existing.get('name') if existing else None
        self.has_stored_password = bool(existing and existing.get('has_password'))

        self.values = defaults(self.kind)
        if existing:
            for key in self.values:
                if key in existing and existing[key] is not None:
                    self.values[key] = existing[key]
            if self.kind == 'mount':
                self.values['password'] = None  # None = keep the stored password
        self.initial = json.dumps(self.values, sort_keys=True)

        self.fields = []
        self.passed_check = None
        self.stored_name = None
        self.rows = None
        self._initialised = False

    # ---------------------------------------------------------------- lifecycle

    def onInit(self):
        if self._initialised:
            return
        self._initialised = True
        self.rows = self.getControl(ROWS)
        heading = {('mount', False): 32012, ('mount', True): 32013,
                   ('share', False): 32014, ('share', True): 32015}[(self.kind, bool(self.original))]
        self.getControl(HEADING).setLabel(lang(heading))
        self.set_status(lang(32073), COLOUR_MUTED)
        self.build_rows()
        self.setFocusId(ROWS)

    def onClick(self, control_id):
        if control_id == ROWS:
            self.edit_field(self.rows.getSelectedPosition())
        elif control_id == BTN_CHECK:
            self.do_check()
        elif control_id == BTN_STORE:
            self.do_store()
        elif control_id == BTN_CANCEL:
            self.cancel()

    def onAction(self, action):
        if action.getId() in CLOSE_ACTIONS:
            self.cancel()

    def cancel(self):
        dirty = json.dumps(self.values, sort_keys=True) != self.initial
        if dirty and not xbmcgui.Dialog().yesno(lang(32011), lang(32096)):
            return
        self.close()

    # ---------------------------------------------------------------- rows

    def build_rows(self, keep_position=None):
        self.fields = fields_for(self.kind, self.values['proto'])
        listitems = []
        for field in self.fields:
            listitem = xbmcgui.ListItem(label=self.field_label(field), label2=self.display(field),
                                        offscreen=True)
            listitem.setProperty('hint', lang(field.hint) if field.hint else '')
            listitems.append(listitem)
        self.rows.reset()
        self.rows.addItems(listitems)
        if keep_position is not None:
            self.rows.selectItem(min(keep_position, len(listitems) - 1))

    def refresh_rows(self):
        for index, field in enumerate(self.fields):
            self.rows.getListItem(index).setLabel2(self.display(field))

    @staticmethod
    def field_label(field):
        return lang(field.label) + (' *' if field.required else '')

    @staticmethod
    def choice_label(choice):
        return lang(choice[1]) if isinstance(choice[1], int) else choice[1]

    def display(self, field):
        value = self.values.get(field.key)
        if field.kind == CHOICE:
            for choice in field.choices:
                if choice[0] == value:
                    return self.choice_label(choice)
            return str(value)
        if field.kind == BOOL:
            return lang(32043) if value else lang(32044)
        if field.kind == PASSWORD:
            if value is None:
                return coloured(lang(32047) if self.has_stored_password else lang(32046), COLOUR_MUTED)
            return '********' if value else coloured(lang(32046), COLOUR_MUTED)
        if value:
            return value
        return coloured(lang(32049), COLOUR_ERROR) if field.required else coloured(lang(32046), COLOUR_MUTED)

    # ---------------------------------------------------------------- editing

    def edit_field(self, position):
        if not 0 <= position < len(self.fields):
            return
        field = self.fields[position]
        current = self.values.get(field.key)

        if field.kind == CHOICE:
            values = [choice[0] for choice in field.choices]
            labels = [self.choice_label(choice) for choice in field.choices]
            selection = xbmcgui.Dialog().select(lang(field.label), labels,
                                                preselect=values.index(current) if current in values else 0)
            if selection < 0:
                return
            new = values[selection]
            if field.key == 'proto' and new != current:
                self.values['proto'] = new
                if self.kind == 'mount':
                    self.values['vers'] = '' if new == 'cifs' else '4'
                self.changed()
                self.build_rows(keep_position=position)
                return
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
        self.refresh_rows()

    def keyboard(self, field, current, hidden=False):
        keyboard = xbmc.Keyboard(current or '', lang(field.label), hidden)
        keyboard.doModal()
        if not keyboard.isConfirmed():
            return None
        text = keyboard.getText()
        return text if hidden else text.strip()

    def pick_folder(self, field, current):
        choice = xbmcgui.Dialog().select(lang(field.label), [lang(32070), lang(32071)])
        if choice == 0:
            start = (current or '/').rstrip('/') + '/'
            result = xbmcgui.Dialog().browse(0, lang(field.label), 'local', '', False, False, start)
            if not result or result == start:
                return None
            return result.rstrip('/') or '/'
        if choice == 1:
            return self.keyboard(field, current)
        return None

    def pick_remote(self, field, current):
        choice = xbmcgui.Dialog().select(lang(field.label), [lang(32072), lang(32071)])
        if choice == 1:
            return self.keyboard(field, current)
        if choice != 0:
            return None
        if not self.values.get('server'):
            xbmcgui.Dialog().ok(lang(field.label), lang(32088))
            return None
        request = {'proto': self.values['proto'], 'server': self.values['server'],
                   'username': self.values.get('username', ''), 'domain': self.values.get('domain', ''),
                   'password': self.values.get('password'), 'original': self.original}
        try:
            with Busy():
                items = helper_client.call('discover', request, timeout=40).get('items', [])
        except helper_client.HelperError as error:
            xbmcgui.Dialog().ok(lang(32083), str(error))
            return self.keyboard(field, current)
        if not items:
            xbmcgui.Dialog().ok(lang(field.label), lang(32095))
            return self.keyboard(field, current)
        heading = lang(32086 if self.values['proto'] == 'cifs' else 32087)
        selection = xbmcgui.Dialog().select(heading, [item.get('label', item.get('value')) for item in items])
        return items[selection]['value'] if selection >= 0 else None

    def changed(self):
        self.passed_check = None
        self.set_status(lang(32073), COLOUR_MUTED)

    # ---------------------------------------------------------------- check / store

    def payload(self):
        item = dict((field.key, self.values.get(field.key)) for field in self.fields)
        return {'kind': self.kind, 'original': self.original, 'item': item}

    def snapshot(self):
        return json.dumps(self.payload(), sort_keys=True)

    def missing_fields(self):
        return [lang(field.label) for field in self.fields
                if field.required and not self.values.get(field.key)]

    def set_status(self, text, colour):
        self.getControl(STATUS).setText(coloured(text, colour))

    def do_check(self):
        missing = self.missing_fields()
        if missing:
            self.set_status(lang(32082) % ', '.join(missing), COLOUR_ERROR)
            return
        try:
            with Busy():
                reply = helper_client.call('check', self.payload(), timeout=90)
        except helper_client.HelperError as error:
            self.passed_check = None
            self.set_status('%s: %s' % (lang(32076), error), COLOUR_ERROR)
            return
        self.passed_check = self.snapshot()
        text = '%s: %s' % (lang(32075), reply.get('message', ''))
        for warning in reply.get('warnings') or []:
            text += '[CR]' + coloured('- ' + warning, 'ffe0b074')
        self.set_status(text, COLOUR_OK)

    def do_store(self):
        missing = self.missing_fields()
        if missing:
            xbmcgui.Dialog().ok(lang(32083), lang(32082) % ', '.join(missing))
            return
        if self.passed_check != self.snapshot():
            if not xbmcgui.Dialog().yesno(lang(32010), lang(32077)):
                return
        try:
            with Busy():
                reply = helper_client.call('store', self.payload(), timeout=180)
        except helper_client.HelperError as error:
            self.set_status('%s: %s' % (lang(32083), error), COLOUR_ERROR)
            xbmcgui.Dialog().ok(lang(32083), str(error))
            return
        show_warnings(lang(32078), reply.get('message'), reply.get('warnings'))
        self.stored_name = reply.get('name') or self.values.get('name')
        self.close()
