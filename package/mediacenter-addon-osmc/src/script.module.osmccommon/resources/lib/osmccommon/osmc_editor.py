# -*- coding: utf-8 -*-
"""
    Copyright (C) 2014-2026 OSMC

    This file is part of script.module.osmccommon

    SPDX-License-Identifier: GPL-2.0-or-later
    See LICENSES/GPL-2.0-or-later for more information.

    An editor for one thing a module manages (an entry, a profile, a connection...), built
    from Kodi's own dialogs: a select list with one row per setting (its value on the row,
    a hint below), then Check and Store. OK on a row edits it with the fitting input.

    Check asks the backend to test the settings without changing anything; Store writes
    them, and settings that have not passed a check are stored only after a question. Both
    go to the module's action group as {"kind", "original", "item"}, the payload the app
    helpers already take. Leaving with unsaved changes asks first.

        class EntryEditor(FieldEditor):
            GROUP = 'myapp'
            def fields(self):
                return [Field('name', 32021, 32050, required=True),
                        Field('readonly', 32030, kind=BOOL), ...]

        stored_name = EntryEditor(heading, lang, defaults, existing, kind='entry').edit()

    Secrets (SECRETS) are never sent back by a backend: None means "keep the stored one",
    and existing['has_<key>'] (or STORED_FLAGS) tells whether one is stored. Rows may depend
    on values (fields() is asked again after every change); the cursor stays on the setting
    that was edited. Subclasses add kinds by overriding display() and edit_field().
"""

import json

import xbmcgui

from . import osmc_actions, osmc_ui
from .osmc_ui import COLOUR_ERROR, COLOUR_MUTED, COLOUR_OK, COLOUR_WARN, coloured, common_lang

TEXT, PASSWORD, BOOL, CHOICE, NUMBER, FOLDER = 'text', 'password', 'bool', 'choice', 'number', 'folder'


class Field(object):
    __slots__ = ('key', 'label', 'hint', 'kind', 'required', 'choices')

    def __init__(self, key, label, hint=0, kind=TEXT, required=False, choices=None):
        self.key = key
        self.label = label          # string id of the module, or text
        self.hint = hint
        self.kind = kind
        self.required = required
        self.choices = choices or []  # CHOICE: [(value, string id or text)]


class FieldEditor(object):
    """Run with edit(); returns what the backend's store reply names (or the "name" value),
    or None when nothing was stored."""

    GROUP = None                 # the module's action group in osmc-actiond
    CHECK_ACTION = 'check'       # None: no Check row
    STORE_ACTION = 'store'
    CHECK_TIMEOUT = 90
    STORE_TIMEOUT = 180
    SECRETS = ()                 # keys a backend never sends back
    STORED_FLAGS = {}            # secret key -> flag in existing (default 'has_<key>')
    FIELDS = []

    def __init__(self, heading, lang, defaults, existing=None, kind=None):
        self.dialog = xbmcgui.Dialog()
        self.heading = heading
        self.lang = lang
        self.kind = kind
        self.existing = existing or {}
        self.original = self.existing.get('name') if existing else None
        self.values = dict(defaults)
        if existing:
            for key in self.values:
                if existing.get(key) is not None:
                    self.values[key] = existing[key]
            for key in self.SECRETS:
                self.values[key] = None  # keep the stored secret unless a new one is typed
        self.initial = json.dumps(self.values, sort_keys=True)
        self.passed_check = None
        self.status = (common_lang(osmc_ui.NOT_CHECKED), COLOUR_MUTED)
        self.shown = []

    # ---------------------------------------------------------------- what is shown

    def fields(self):
        """The rows for the current values (override for rows that come and go)."""
        return list(self.FIELDS)

    def text(self, value):
        return osmc_ui.text_of(value, self.lang)

    def field_label(self, field):
        return self.text(field.label) + (' *' if field.required else '')

    def stored(self, key):
        return bool(self.existing.get(self.STORED_FLAGS.get(key, 'has_%s' % key)))

    def unset(self, field):
        if field.required:
            return coloured(common_lang(osmc_ui.REQUIRED), COLOUR_ERROR)
        return coloured(common_lang(osmc_ui.NOT_SET), COLOUR_MUTED)

    def display(self, field):
        value = self.values.get(field.key)
        if field.kind == BOOL:
            return common_lang(osmc_ui.YES if value else osmc_ui.NO)
        if field.kind == CHOICE:
            return next(iter(self.text(text) for choice, text in field.choices if choice == value),
                        str(value) if value not in (None, '') else self.unset(field))
        if field.key in self.SECRETS or field.kind == PASSWORD:
            if value is None and self.stored(field.key):
                return coloured(common_lang(osmc_ui.KEPT), COLOUR_MUTED)
            return '********' if value else self.unset(field)
        if value not in (None, ''):
            return str(value)
        return self.unset(field)

    def rows(self):
        self.shown = self.fields()
        rows = [xbmcgui.ListItem('%s:  %s' % (self.field_label(field), self.display(field)),
                                 self.text(field.hint) if field.hint else '', offscreen=True)
                for field in self.shown]
        if self.CHECK_ACTION:
            rows.append(xbmcgui.ListItem('[B]%s[/B]' % common_lang(osmc_ui.CHECK), coloured(*self.status),
                                         offscreen=True))
        rows.append(xbmcgui.ListItem('[B]%s[/B]' % common_lang(osmc_ui.STORE),
                                     common_lang(osmc_ui.STORE_HINT), offscreen=True))
        return rows

    # ---------------------------------------------------------------- the loop

    def edit(self):
        position = 0
        while True:
            rows = self.rows()
            choice = self.dialog.select(self.heading, rows, preselect=min(position, len(rows) - 1),
                                        useDetails=True)
            if choice < 0:
                if not self.dirty() or osmc_ui.yesno_default_no(
                        self.heading, common_lang(osmc_ui.DISCARD_CHANGES),
                        nolabel=common_lang(osmc_ui.KEEP_EDITING), yeslabel=common_lang(osmc_ui.DISCARD)):
                    return None
                continue
            position = choice
            fields = self.shown
            if choice < len(fields):
                key = fields[choice].key
                self.edit_field(fields[choice])
                keys = [field.key for field in self.fields()]
                position = keys.index(key) if key in keys else choice  # stay on that setting
            elif self.CHECK_ACTION and choice == len(fields):
                self.do_check()
            else:
                stored = self.do_store()
                if stored:
                    return stored

    def dirty(self):
        return json.dumps(self.values, sort_keys=True) != self.initial

    # ---------------------------------------------------------------- editing

    def changed(self, key, old, new):
        """A value changed: an earlier check no longer counts. Override to follow a change
        (e.g. a value that follows another one while it is still the default); call this too."""
        self.passed_check = None
        self.status = (common_lang(osmc_ui.NOT_CHECKED), COLOUR_MUTED)

    def pick_folder(self, field, current):
        choice = osmc_ui.choose(self.text(field.label), [(common_lang(osmc_ui.BROWSE), 'browse'),
                                                         (common_lang(osmc_ui.TYPE_IT_IN), 'type')])
        if choice == 'browse':
            start = (current or '/').rstrip('/') + '/'
            result = self.dialog.browse(0, self.text(field.label), 'local', '', False, False, start)
            if not result or result == start:
                return None
            return result.rstrip('/') or '/'
        if choice == 'type':
            return osmc_ui.keyboard(self.text(field.label), current)
        return None

    def edit_field(self, field):
        current = self.values.get(field.key)
        if field.kind == BOOL:
            new = not current
        elif field.kind == CHOICE:
            values = [choice for choice, _ in field.choices]
            selection = self.dialog.select(self.text(field.label), [self.text(text) for _, text in field.choices],
                                           preselect=values.index(current) if current in values else 0)
            if selection < 0:
                return
            new = values[selection]
        elif field.kind == PASSWORD or field.key in self.SECRETS:
            new = osmc_ui.keyboard(self.text(field.label), '', hidden=field.kind == PASSWORD)
        elif field.kind == NUMBER:
            text = self.dialog.numeric(0, self.text(field.label), str(current or ''))
            new = int(text) if text not in (None, '') and str(text).isdigit() else None
        elif field.kind == FOLDER:
            new = self.pick_folder(field, current)
        else:
            new = osmc_ui.keyboard(self.text(field.label), current)
        if new is None or new == current:
            return
        self.values[field.key] = new
        self.changed(field.key, current, new)

    # ---------------------------------------------------------------- check / store

    def payload(self):
        keys = [field.key for field in self.fields()]
        item = dict((key, self.values.get(key)) for key in keys)
        return {'kind': self.kind, 'original': self.original, 'item': item}

    def snapshot(self):
        return json.dumps(self.payload(), sort_keys=True)

    def missing_fields(self):
        missing = []
        for field in self.fields():
            value = self.values.get(field.key)
            if not field.required:
                continue
            if value is None and field.key in self.SECRETS and self.stored(field.key):
                continue  # the stored one is kept
            if value in (None, ''):
                missing.append(self.text(field.label))
        return missing

    def backend(self, action, timeout):
        with osmc_ui.Busy():
            return osmc_actions.call(self.GROUP, action, self.payload(), timeout)

    def do_check(self):
        missing = self.missing_fields()
        if missing:
            self.status = (common_lang(osmc_ui.FILL_IN) % ', '.join(missing), COLOUR_ERROR)
            self.dialog.ok(common_lang(osmc_ui.CHECK), self.status[0])
            return False
        try:
            reply = self.backend(self.CHECK_ACTION, self.CHECK_TIMEOUT)
        except osmc_actions.ActionError as error:
            self.passed_check = None
            self.status = ('%s: %s' % (common_lang(osmc_ui.CHECK_FAILED), error), COLOUR_ERROR)
            self.dialog.ok(common_lang(osmc_ui.CHECK_FAILED), str(error))
            return False
        self.passed_check = self.snapshot()
        warnings = reply.get('warnings') or []
        self.status = ('%s: %s' % (common_lang(osmc_ui.CHECK_PASSED), reply.get('message', '')),
                       COLOUR_WARN if warnings else COLOUR_OK)
        osmc_ui.show_result(common_lang(osmc_ui.CHECK_PASSED), reply.get('message', ''), warnings)
        return True

    def do_store(self):
        missing = self.missing_fields()
        if missing:
            self.dialog.ok(common_lang(osmc_ui.ERROR), common_lang(osmc_ui.FILL_IN) % ', '.join(missing))
            return None
        if self.CHECK_ACTION and self.passed_check != self.snapshot():
            if not self.dialog.yesno(common_lang(osmc_ui.STORE), common_lang(osmc_ui.STORE_UNCHECKED)):
                return None
        try:
            reply = self.backend(self.STORE_ACTION, self.STORE_TIMEOUT)
        except osmc_actions.ActionError as error:
            self.status = ('%s: %s' % (common_lang(osmc_ui.ERROR), error), COLOUR_ERROR)
            self.dialog.ok(common_lang(osmc_ui.ERROR), str(error))
            return None
        osmc_ui.show_result(common_lang(osmc_ui.STORED), reply.get('message'), reply.get('warnings'))
        return reply.get('name') or self.values.get('name') or True
