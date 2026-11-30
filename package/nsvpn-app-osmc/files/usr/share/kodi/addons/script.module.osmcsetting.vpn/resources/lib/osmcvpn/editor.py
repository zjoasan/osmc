# -*- coding: utf-8 -*-
"""
    Editor for an OpenVPN or WireGuard profile, on the app.osmc core's FieldEditor (a select
    list with one row per setting and its hint, then Check and Store, built from Kodi's own
    dialogs). What is the VPN's own stays here:

      - OpenVPN profiles are built from the provider's .ovpn file (certificates next to it
        are inlined);
      - WireGuard profiles can be imported from a .conf file or typed in, and a new key pair
        can be generated.

    Check tests without changing anything (OpenVPN: a real login without routes, WireGuard:
    a handshake on a throw-away interface). Store writes the profile. Both go to the helper
    through osmc-actiond (group "vpn") as {"kind", "original", "item"}.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import json
import posixpath

from osmccommon import osmc_actions, osmc_ui
from osmccommon.osmc_editor import BOOL, PASSWORD, TEXT, Field, FieldEditor

from . import importers
from .common import COLOUR_ERROR, COLOUR_MUTED, COLOUR_WARN, GROUP, Busy, coloured, lang, notify

# the VPN's own kinds of rows, besides the core's TEXT, PASSWORD and BOOL
KEY, SECRET_KEY, OVPN_FILE, WG_IMPORT = 'key', 'secret_key', 'ovpn_file', 'wg_import'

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

# secrets the helper never sends back; None = keep the stored value (existing['has_<key>'])
SECRETS = {'openvpn': ('password', 'passphrase'), 'wireguard': ('private_key', 'preshared_key')}


class ProfileEditor(FieldEditor):
    """Run with edit(); returns the stored profile name, or None if nothing was stored."""

    GROUP = GROUP
    CHECK_TIMEOUT = 90
    STORE_TIMEOUT = 120

    def __init__(self, kind, existing=None):
        self.SECRETS = SECRETS[kind]
        self.FIELDS = FIELDS[kind]
        heading = lang(HEADINGS[(kind, bool(existing and existing.get('name')))])
        super(ProfileEditor, self).__init__(heading, lang, DEFAULTS[kind], existing, kind=kind)
        if existing and kind == 'openvpn':
            self.values['config'] = None  # keep the stored config unless a new file is chosen
            self.initial = json.dumps(self.values, sort_keys=True)

    # ---------------------------------------------------------------- display

    def display(self, field):
        value = self.values.get(field.key)
        if field.kind == WG_IMPORT:
            return coloured(lang(32048), COLOUR_MUTED)
        if field.kind == OVPN_FILE:
            name = self.values.get('config_name') or ''
            if value is None and self.original:
                return '%s %s' % (name, coloured(osmc_ui.common_lang(osmc_ui.KEPT), COLOUR_MUTED))
            if value:
                return name or lang(32046)
            return self.unset(field)
        if field.kind == KEY and value:
            return value[:6] + '…' + value[-4:] if len(value) > 12 else '********'
        return super(ProfileEditor, self).display(field)

    def report(self, notes, problem):
        """Import notes: a dialog when something needs attention, else a notification."""
        if problem:
            self.dialog.ok(self.heading, '[CR]'.join(notes))
        else:
            notify(self.heading, notes[0])

    # ---------------------------------------------------------------- editing

    def edit_field(self, field):
        if field.kind == OVPN_FILE:
            self.import_ovpn()
        elif field.kind == WG_IMPORT:
            self.import_wireguard()
        elif field.kind == KEY:
            self.edit_private_key(field)
        else:
            super(ProfileEditor, self).edit_field(field)

    def set_value(self, key, value):
        old = self.values.get(key)
        self.values[key] = value
        self.changed(key, old, value)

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
        self.values['config_name'] = posixpath.basename(path)
        self.default_name(path)
        self.set_value('config', text)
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
        self.changed('import', None, path)
        notes = [lang(32086) % posixpath.basename(path)]
        if ignored:
            notes.append(coloured(lang(32089) % ', '.join(ignored), COLOUR_WARN))
        self.report(notes, len(notes) > 1)

    def edit_private_key(self, field):
        choice = self.dialog.select(lang(field.label), [lang(32072), lang(32073)])
        if choice == 0:
            new = osmc_ui.keyboard(lang(field.label), self.values.get(field.key) or '')
            if new:
                self.set_value(field.key, new)
        elif choice == 1:
            try:
                with Busy():
                    reply = osmc_actions.call(GROUP, 'genkey', {}, timeout=30)
            except osmc_actions.ActionError as error:
                self.dialog.ok(lang(32083), str(error))
                return
            self.set_value(field.key, reply['private_key'])
            self.dialog.ok(lang(field.label), lang(32090) % reply.get('public_key', ''))

    # ---------------------------------------------------------------- check / store

    def payload(self):
        """What the helper takes: every value (config_name too), not the import row."""
        item = dict((key, value) for key, value in self.values.items() if key != 'import')
        return {'kind': self.kind, 'original': self.original, 'item': item}

    def missing_fields(self):
        missing = []
        for field in self.fields():
            if not field.required:
                continue
            value = self.values.get(field.key)
            if value is None and self.original and (field.key in self.SECRETS or field.kind == OVPN_FILE):
                continue  # the stored value is kept
            if not value:
                missing.append(lang(field.label))
        return missing
