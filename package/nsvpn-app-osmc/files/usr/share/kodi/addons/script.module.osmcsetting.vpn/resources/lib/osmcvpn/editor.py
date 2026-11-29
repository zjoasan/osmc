# -*- coding: utf-8 -*-
"""
    Editor for an OpenVPN or WireGuard profile, built from Kodi's own dialogs.

    A select list with one row per setting (the value on the row, a hint below it),
    then Check and Store. OK on a row edits it with the fitting Kodi input.
    OpenVPN profiles are built from the provider's .ovpn file (certificates next to
    it are inlined). WireGuard profiles can be imported from a .conf file or typed
    in, and a new key pair can be generated.

    Check tests without changing anything (OpenVPN: a real login without routes,
    WireGuard: a handshake on a throw-away interface). Store writes the profile.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import json
import posixpath

import xbmc
import xbmcgui

from . import helper_client, importers
from .common import (COLOUR_ERROR, COLOUR_MUTED, COLOUR_OK, COLOUR_WARN, Busy, coloured, lang, notify,
                     show_result, yesno_default_no)

TEXT, PASSWORD, KEY, SECRET_KEY, BOOL, OVPN_FILE, WG_IMPORT = range(7)
SECRET_KINDS = (PASSWORD, KEY, SECRET_KEY)


class Field(object):
    __slots__ = ('key', 'label', 'hint', 'kind', 'required')

    def __init__(self, key, label, hint=0, kind=TEXT, required=False):
        self.key = key
        self.label = label
        self.hint = hint
        self.kind = kind
        self.required = required


FIELDS = {
    'openvpn': [
        Field('name', 32020, 32050, TEXT, True),
        Field('config', 32021, 32051, OVPN_FILE, True),
        Field('username', 32022, 32052),
        Field('password', 32023, 32053, PASSWORD),
        Field('passphrase', 32024, 32054, PASSWORD),
        Field('dns', 32025, 32055, BOOL),
        Field('autostart', 32026, 32056, BOOL),
    ],
    'wireguard': [
        Field('name', 32020, 32050, TEXT, True),
        Field('import', 32027, 32057, WG_IMPORT),
        Field('private_key', 32028, 32058, KEY, True),
        Field('address', 32029, 32059, TEXT, True),
        Field('dns', 32030, 32060),
        Field('peer_public_key', 32031, 32061, TEXT, True),
        Field('preshared_key', 32032, 32062, SECRET_KEY),
        Field('endpoint', 32033, 32063, TEXT, True),
        Field('allowed_ips', 32034, 32064, TEXT, True),
        Field('keepalive', 32035, 32065),
        Field('mtu', 32036, 32066),
        Field('autostart', 32026, 32056, BOOL),
    ],
}

DEFAULTS = {
    'openvpn': {'name': '', 'config': None, 'config_name': '', 'username': '', 'password': '',
                'passphrase': '', 'dns': True, 'autostart': False},
    'wireguard': {'name': '', 'private_key': '', 'address': '', 'dns': '', 'peer_public_key': '',
                  'preshared_key': '', 'endpoint': '', 'allowed_ips': '0.0.0.0/0, ::/0', 'keepalive': '25',
                  'mtu': '', 'autostart': False},
}

HEADINGS = {('openvpn', False): 32016, ('openvpn', True): 32017,
            ('wireguard', False): 32018, ('wireguard', True): 32019}

# secrets the helper never sends back; None = keep the stored value
SECRETS = {'openvpn': ('password', 'passphrase'), 'wireguard': ('private_key', 'preshared_key')}
STORED_FLAGS = {'password': 'has_password', 'passphrase': 'has_passphrase',
                'private_key': 'has_private_key', 'preshared_key': 'has_preshared_key'}


class ProfileEditor(object):
    """Run with edit(); returns the stored profile name, or None if nothing was stored."""

    def __init__(self, kind, existing=None):
        self.dialog = xbmcgui.Dialog()
        self.kind = kind
        self.existing = existing or {}
        self.original = existing.get('name') if existing else None
        self.fields = FIELDS[kind]
        self.heading = lang(HEADINGS[(kind, bool(self.original))])

        self.values = dict(DEFAULTS[kind])
        if existing:
            for key in self.values:
                if existing.get(key) is not None:
                    self.values[key] = existing[key]
            for key in SECRETS[kind]:
                self.values[key] = None
            if kind == 'openvpn':
                self.values['config'] = None  # keep the stored config unless a new file is chosen
        self.initial = json.dumps(self.values, sort_keys=True)

        self.passed_check = None
        self.status = (lang(32074), COLOUR_MUTED)  # Not checked yet.

    # ---------------------------------------------------------------- the list

    def rows(self):
        rows = []
        for field in self.fields:
            rows.append(xbmcgui.ListItem('%s:  %s' % (self.field_label(field), self.display(field)),
                                         lang(field.hint) if field.hint else '', offscreen=True))
        rows.append(xbmcgui.ListItem('[B]%s[/B]' % lang(32013), coloured(*self.status), offscreen=True))
        rows.append(xbmcgui.ListItem('[B]%s[/B]' % lang(32014), lang(32162), offscreen=True))
        return rows

    def edit(self):
        position = 0
        while True:
            choice = self.dialog.select(self.heading, self.rows(), preselect=position, useDetails=True)
            if choice < 0:
                if not self.dirty() or yesno_default_no(self.heading, lang(32085),
                                                        nolabel=lang(32140), yeslabel=lang(32139)):
                    return None
                continue
            position = choice
            if choice < len(self.fields):
                self.edit_field(self.fields[choice])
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

    def stored(self, key):
        return bool(self.existing.get(STORED_FLAGS.get(key, '')))

    def display(self, field):
        value = self.values.get(field.key)
        muted_unset = coloured(lang(32043), COLOUR_MUTED)
        if field.kind == BOOL:
            return lang(32041) if value else lang(32042)
        if field.kind == WG_IMPORT:
            return coloured(lang(32048), COLOUR_MUTED)
        if field.kind == OVPN_FILE:
            name = self.values.get('config_name') or ''
            if value is None and self.original:
                return '%s %s' % (name, coloured(lang(32046), COLOUR_MUTED))
            if value:
                return name or lang(32046)
            return coloured(lang(32045), COLOUR_ERROR)
        if field.kind in SECRET_KINDS:
            if value is None:
                return coloured(lang(32044), COLOUR_MUTED) if self.stored(field.key) else muted_unset
            if value:
                if field.kind == KEY:
                    return value[:6] + '…' + value[-4:] if len(value) > 12 else '********'
                return '********'
            return coloured(lang(32045), COLOUR_ERROR) if field.required else muted_unset
        if value:
            return str(value)
        return coloured(lang(32045), COLOUR_ERROR) if field.required else muted_unset

    def changed(self):
        """A value changed: an earlier check no longer counts."""
        self.passed_check = None
        self.status = (lang(32074), COLOUR_MUTED)

    def report(self, notes, problem):
        """Import notes: a dialog when something needs attention, else a notification."""
        if problem:
            self.dialog.ok(self.heading, '[CR]'.join(notes))
        else:
            notify(self.heading, notes[0])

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
        if field.kind == BOOL:
            self.values[field.key] = not current
            self.changed()
        elif field.kind == OVPN_FILE:
            self.import_ovpn()
        elif field.kind == WG_IMPORT:
            self.import_wireguard()
        elif field.kind == KEY:
            self.edit_private_key(field)
        else:
            hidden = field.kind == PASSWORD
            new = self.keyboard(field, '' if field.kind in SECRET_KINDS else current, hidden)
            if new is not None and new != current:
                self.values[field.key] = new
                self.changed()

    def browse_file(self, heading, mask):
        choice = self.dialog.select(heading, [lang(32070), lang(32071)])
        if choice < 0:
            return None
        shares, start = ('local', '/home/osmc/') if choice == 0 else ('files', '')
        path = self.dialog.browse(1, heading, shares, mask, False, False, start)
        if not path or path == start or path.endswith('/'):
            return None
        return path

    def default_name(self, path):
        if not self.values.get('name'):
            self.values['name'] = importers.profile_name_from(path)

    def import_ovpn(self):
        path = self.browse_file(lang(32021), '.ovpn|.conf')
        if not path:
            return
        try:
            text, info = importers.import_ovpn(path)
        except (IOError, OSError, UnicodeError):
            self.dialog.ok(lang(32083), lang(32091) % path)
            return
        self.values['config'] = text
        self.values['config_name'] = posixpath.basename(path)
        self.default_name(path)
        self.changed()
        notes = [lang(32086) % self.values['config_name']]
        if info['missing']:
            notes.append(coloured(lang(32087) % ', '.join(info['missing']), COLOUR_ERROR))
        if info['needs_auth'] and not self.values.get('username'):
            notes.append(coloured(lang(32088), COLOUR_WARN))
        self.report(notes, len(notes) > 1)

    def import_wireguard(self):
        path = self.browse_file(lang(32027), '.conf')
        if not path:
            return
        data = importers.vfs_reader(path)
        if data is None:
            self.dialog.ok(lang(32083), lang(32091) % path)
            return
        values, ignored = importers.parse_wireguard(importers.decode(data))
        for key, value in values.items():
            self.values[key] = value
        if 'preshared_key' not in values:
            self.values['preshared_key'] = ''
        self.default_name(path)
        self.changed()
        notes = [lang(32086) % posixpath.basename(path)]
        if ignored:
            notes.append(coloured(lang(32089) % ', '.join(ignored), COLOUR_WARN))
        self.report(notes, len(notes) > 1)

    def edit_private_key(self, field):
        choice = self.dialog.select(lang(field.label), [lang(32072), lang(32073)])
        if choice == 0:
            new = self.keyboard(field, self.values.get(field.key) or '')
            if new:
                self.values[field.key] = new
                self.changed()
        elif choice == 1:
            try:
                with Busy():
                    reply = helper_client.call('genkey', {})
            except helper_client.HelperError as error:
                self.dialog.ok(lang(32083), str(error))
                return
            self.values[field.key] = reply['private_key']
            self.changed()
            self.dialog.ok(lang(field.label), lang(32090) % reply.get('public_key', ''))

    # ---------------------------------------------------------------- check / store

    def payload(self):
        item = dict((key, value) for key, value in self.values.items() if key != 'import')
        return {'kind': self.kind, 'original': self.original, 'item': item}

    def snapshot(self):
        return json.dumps(self.payload(), sort_keys=True)

    def missing_fields(self):
        missing = []
        for field in self.fields:
            if not field.required:
                continue
            value = self.values.get(field.key)
            if value is None and (self.original and (field.kind in SECRET_KINDS or field.kind == OVPN_FILE)):
                continue  # stored value is kept
            if not value:
                missing.append(lang(field.label))
        return missing

    def do_check(self):
        missing = self.missing_fields()
        if missing:
            self.status = (lang(32082) % ', '.join(missing), COLOUR_ERROR)
            self.dialog.ok(lang(32013), self.status[0])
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
        """Stores the profile; returns its name, or None if it was not stored."""
        missing = self.missing_fields()
        if missing:
            self.dialog.ok(lang(32083), lang(32082) % ', '.join(missing))
            return None
        if self.passed_check != self.snapshot():
            if not self.dialog.yesno(lang(32014), lang(32077)):
                return None
        try:
            with Busy():
                reply = helper_client.call('store', self.payload(), timeout=120)
        except helper_client.HelperError as error:
            self.status = ('%s: %s' % (lang(32083), error), COLOUR_ERROR)
            self.dialog.ok(lang(32083), str(error))
            return None
        show_result(lang(32078), reply.get('message'), reply.get('warnings'))
        return reply.get('name') or self.values.get('name')
