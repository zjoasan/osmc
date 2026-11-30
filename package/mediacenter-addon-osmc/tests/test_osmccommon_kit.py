# -*- coding: utf-8 -*-
"""
    Tests for the shared module kit in script.module.osmccommon: osmc_ui, osmc_actions,
    osmc_folder, osmc_watcher and osmc_editor. Kodi is faked (kodistubs.py) and so is the
    backend client, so they run anywhere:

        python3 tests/test_osmccommon_kit.py
"""

import os
import sys
import tempfile
import textwrap
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
COMMON = os.path.join(HERE, '..', 'src', 'script.module.osmccommon')
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(COMMON, 'resources', 'lib'))

import kodistubs  # noqa: E402

kodi = kodistubs.install()
kodi.addon('script.module.osmccommon', COMMON, 'OSMC Common Code')


# ---- a scripted stand-in for osmc_actiond_client
class FakeActionError(Exception):
    def __init__(self, message, code='failed', reply=None):
        super(FakeActionError, self).__init__(message)
        self.code = code
        self.reply = reply or {}


class FakeUnavailable(FakeActionError):
    def __init__(self, message, reply=None):
        super(FakeUnavailable, self).__init__(message, 'unavailable', reply)


fake = types.ModuleType('osmc_actiond_client')
fake.ActionError, fake.Unavailable = FakeActionError, FakeUnavailable
fake.FINISHED = ('done', 'failed', 'timeout', 'cancelled')
fake.state = {}


def reset_fake():
    fake.state = {'calls': [], 'replies': {}, 'job_states': [], 'detached': [], 'cancelled': []}


def fake_call(group, action, payload=None, timeout=None):
    fake.state['calls'].append((group, action, payload))
    reply = fake.state['replies'].get((group, action), {'ok': True})
    if isinstance(reply, Exception):
        raise reply
    return dict(reply)


def fake_submit(group, action, payload=None):
    fake.state['calls'].append((group, action, payload))
    return {'id': 'job1', 'state': 'queued', 'title': 'Doing it'}


def fake_job(job_id):
    states = fake.state['job_states']
    return states.pop(0) if len(states) > 1 else dict(states[0])


def fake_result_of(job):
    if job['state'] == 'done':
        return dict(job.get('result') or {}, ok=True)
    raise FakeActionError(job.get('error') or job['state'], job.get('code') or job['state'])


fake.call, fake.submit, fake.job = fake_call, fake_submit, fake_job
fake.finished = lambda job: job.get('state') in fake.FINISHED
fake.detach = lambda job_id: fake.state['detached'].append(job_id) or {'id': job_id, 'state': 'running'}
fake.cancel = lambda job_id: fake.state['cancelled'].append(job_id) or {'id': job_id, 'state': 'running'}
fake.wait = lambda job_id, timeout=None, poll=0.5: {'id': job_id, 'state': 'cancelled', 'code': 'cancelled',
                                                    'error': 'Cancelled'}
fake.result_of = fake_result_of
fake.installed = lambda: True
fake.changed_stamp = lambda group: fake.state.get('stamp', 0.0)
sys.modules['osmc_actiond_client'] = fake

from osmccommon import osmc_actions, osmc_editor, osmc_folder, osmc_ui, osmc_watcher  # noqa: E402

osmc_actions.POLL_SECONDS = 0


class Base(unittest.TestCase):

    def setUp(self):
        kodi.reset()
        reset_fake()


class UiTests(Base):

    def test_strings_come_from_osmccommon(self):
        self.assertEqual(osmc_ui.common_lang(osmc_ui.STORE), 'Store')
        self.assertEqual(osmc_ui.text_of(32100), 'Yes')
        self.assertEqual(osmc_ui.text_of('as is'), 'as is')

    def test_label_and_row(self):
        self.assertEqual(osmc_ui.label('My App'), 'My App')
        self.assertEqual(osmc_ui.label('My App', '', 'on', None, 'auto'), 'My App  [LIGHT]•  on  •  auto[/LIGHT]')
        self.assertIn('Not set', osmc_ui.row('Server', ''))
        self.assertEqual(osmc_ui.row('Port', 0), '[B]Port[/B][CR]0')

    def test_result_is_a_notification_unless_there_are_warnings(self):
        osmc_ui.show_result('My App', 'Connected.')
        osmc_ui.show_result('My App', 'Connected.', ['DNS not set'])
        self.assertEqual(kodi.calls('notification'), [('My App', 'Connected.')])
        self.assertEqual(kodi.calls('ok'), [('My App', 'Connected.[CR][CR]- DNS not set')])

    def test_confirm_twice(self):
        kodi.answer('yesno', True, False)
        self.assertFalse(osmc_ui.confirm('Remove', 'Remove it?', twice='And delete its files?'))
        kodi.answer('yesno', True, True)
        self.assertTrue(osmc_ui.confirm('Remove', 'Remove it?', twice='And delete its files?'))
        kodi.answer('yesno', False)
        self.assertFalse(osmc_ui.confirm('Remove', 'Remove it?', twice='never asked'))
        self.assertEqual(len(kodi.calls('yesno')), 5)

    def test_choose_and_keyboard(self):
        kodi.answer('select', 1)
        self.assertEqual(osmc_ui.choose('Do', [('Pause', 'pause'), ('Remove', 'remove')]), 'remove')
        self.assertIsNone(osmc_ui.choose('Do', [('Pause', 'pause')]))
        kodi.answer('keyboard', '  magnet:?xt=1  ')
        self.assertEqual(osmc_ui.keyboard('URL'), 'magnet:?xt=1')
        kodi.answer('keyboard', ' secret ')
        self.assertEqual(osmc_ui.keyboard('Password', hidden=True), ' secret ')
        self.assertIsNone(osmc_ui.keyboard('URL'))

    def test_refresh_folder_marks_the_refresh(self):
        osmc_ui.refresh_folder('osmcmyapp')
        self.assertTrue(osmc_ui.HOME.getProperty('MyOSMC.osmcmyapp.Refreshed'))
        self.assertEqual(kodi.builtins, ['Container.Refresh'])


class ActionTests(Base):

    def test_call_passes_through(self):
        fake.state['replies'][('g', 'a')] = {'ok': True, 'items': [1]}
        self.assertEqual(osmc_actions.call('g', 'a', {'x': 1})['items'], [1])
        self.assertEqual(fake.state['calls'], [('g', 'a', {'x': 1})])

    def test_missing_backend(self):
        saved = osmc_actions.client
        osmc_actions.client = None
        try:
            with self.assertRaises(osmc_actions.Unavailable):
                osmc_actions.call('g', 'a')
            self.assertFalse(osmc_actions.installed())
            self.assertEqual(osmc_actions.changed_stamp('g'), 0.0)
        finally:
            osmc_actions.client = saved

    def test_job_success_shows_progress_and_result(self):
        fake.state['job_states'] = [
            {'id': 'job1', 'state': 'running', 'progress': None, 'text': ''},
            {'id': 'job1', 'state': 'running', 'progress': 40, 'text': 'Starting the daemon'},
            {'id': 'job1', 'state': 'done', 'result': {'message': 'My App started.'}},
        ]
        reply = osmc_actions.run_job('My App', 'service', 'start', {'unit': 'myapp.service'}, expected=10)
        self.assertEqual(reply['message'], 'My App started.')
        self.assertIn(40, [percent for percent, _ in kodi.progress])
        self.assertTrue(any('Starting the daemon' in text for _, text in kodi.progress))
        self.assertEqual(kodi.calls('notification'), [('My App', 'My App started.')])
        self.assertTrue(kodi.calls('progress_close'))

    def test_cancel_leaves_it_running_in_the_background(self):
        fake.state['job_states'] = [{'id': 'job1', 'state': 'running'}]
        kodi.cancel_progress_after = 1
        self.assertIsNone(osmc_actions.run_job('My App', 'service', 'start'))
        self.assertEqual(fake.state['detached'], ['job1'])
        self.assertEqual(fake.state['cancelled'], [])
        self.assertIn('background', kodi.calls('notification')[0][1])

    def test_cancel_can_stop_it_instead(self):
        fake.state['job_states'] = [{'id': 'job1', 'state': 'running'}]
        kodi.cancel_progress_after = 1
        self.assertIsNone(osmc_actions.run_job('Apt', 'apps', 'install', background=False))
        self.assertEqual(fake.state['cancelled'], ['job1'])
        self.assertEqual(kodi.calls('notification'), [('Apt', 'Cancelled.')])

    def test_failure_is_shown(self):
        fake.state['job_states'] = [{'id': 'job1', 'state': 'failed', 'error': 'No space left', 'code': 'failed'}]
        self.assertIsNone(osmc_actions.run_job('My App', 'service', 'start'))
        self.assertEqual(kodi.calls('ok'), [('My App', 'No space left')])


# ---- a module like the app modules, in a temp package so icons resolve next to it
PKG_ROOT = tempfile.mkdtemp(prefix='kit-module-')
os.makedirs(os.path.join(PKG_ROOT, 'kitmodule', 'osmc'))
for name, text in {
    '__init__.py': '',
    'osmc/__init__.py': '',
    'osmc/FO_Icon.png': '',
    'osmc/osmc_setting.py': '''
        from osmccommon.osmc_folder import FolderSettingClass

        class OSMCSettingClass(FolderSettingClass):
            ADDON_ID = 'script.module.osmcsetting.kit'
            MODULE_ID = 'kitmodule'
            NAME = (32000, 'Kit')
            DESCRIPTION = (32999, 'Fallback description')
    ''',
    'plugin.py': '''
        from osmccommon.osmc_folder import FolderPlugin

        class KitPlugin(FolderPlugin):
            ADDON_ID = 'script.module.osmcsetting.kit'
            MODULE_ID = 'kitmodule'

            def run(self):
                if self.params.get('crash'):
                    raise RuntimeError('broken on purpose')
                reply = self.call('kit', 'list')
                if reply is None:
                    self.end_directory(None)
                    return
                actions = [('Pause', 'pause'), ('Remove', 'remove')]
                items = [self.entry_item(name, {'name': name}, context=self.context_menu(actions, name=name))
                         for name in reply.get('items', [])]
                self.end_directory(items)
    ''',
}.items():
    with open(os.path.join(PKG_ROOT, 'kitmodule', name), 'w') as handle:
        handle.write(textwrap.dedent(text))
sys.path.insert(0, PKG_ROOT)
KIT_ADDON = os.path.join(PKG_ROOT, 'addon')
os.makedirs(os.path.join(KIT_ADDON, 'resources', 'language', 'resource.language.en_gb'))
with open(os.path.join(KIT_ADDON, 'resources', 'language', 'resource.language.en_gb', 'strings.po'), 'w') as handle:
    handle.write('msgctxt "#32000"\nmsgid "Kit Module"\nmsgstr ""\n')

from kitmodule.osmc.osmc_setting import OSMCSettingClass  # noqa: E402
from kitmodule.plugin import KitPlugin  # noqa: E402


class FolderTests(Base):

    def setUp(self):
        super(FolderTests, self).setUp()
        kodi.addon('script.module.osmcsetting.kit', KIT_ADDON, 'Kit')

    def test_setting_class(self):
        setting = OSMCSettingClass()
        self.assertEqual(setting.short_name, 'Kit Module')
        self.assertEqual(setting.description, 'Fallback description')
        self.assertTrue(setting.plugin_folder)
        self.assertEqual(setting.focused_icon, os.path.join(PKG_ROOT, 'kitmodule', 'osmc', 'FO_Icon.png'))
        setting.run()
        self.assertEqual(kodi.builtins,
                         ['ActivateWindow(Programs,plugin://service.osmc.settings/?module=kitmodule,return)'])

    def test_folder_items_and_context_menu(self):
        fake.state['replies'][('kit', 'list')] = {'ok': True, 'items': ['one', 'two words']}
        KitPlugin.entry(5, {'module': 'kitmodule'})
        items = kodi.directory['items']
        self.assertTrue(kodi.directory['succeeded'])
        self.assertEqual(kodi.directory['category'], 'Kit')
        self.assertEqual(items[1][0], 'plugin://service.osmc.settings/?module=kitmodule&name=two+words')
        self.assertEqual(items[0][1].context[1],
                         ('Remove', 'RunPlugin(plugin://service.osmc.settings/?module=kitmodule&action=remove&name=one)'))
        self.assertTrue(items[0][1].art['icon'].endswith('kitmodule/osmc/FO_Icon.png'))

    def test_backend_error_is_shown_and_the_folder_fails(self):
        fake.state['replies'][('kit', 'list')] = FakeActionError('Daemon down', 'not_running')
        KitPlugin.entry(5, {'module': 'kitmodule'})
        self.assertEqual(kodi.calls('ok'), [('Kit', 'Daemon down')])
        self.assertFalse(kodi.directory['succeeded'])

    def test_quiet_codes_are_raised_to_the_caller(self):
        fake.state['replies'][('kit', 'list')] = FakeActionError('Password', 'auth')
        plugin = KitPlugin(5, {})
        with self.assertRaises(FakeActionError):
            plugin.call('kit', 'list', quiet_codes=('auth',))
        self.assertEqual(kodi.calls('ok'), [])

    def test_crash_guard(self):
        KitPlugin.entry(5, {'module': 'kitmodule', 'crash': '1'})
        self.assertIn('broken on purpose', kodi.calls('ok')[0][1])
        self.assertFalse(kodi.directory['succeeded'])
        self.assertTrue(any('RuntimeError' in msg for _, msg in kodi.messages))


class KitWatcher(osmc_watcher.FolderWatcher):
    MODULE_ID = 'kitmodule'
    INTERVAL = 0
    value = 1

    def signature(self):
        return self.value


class WatcherTests(Base):

    def show(self, query):
        kodi.info_labels['Container.FolderPath'] = 'plugin://service.osmc.settings/?' + query

    def test_redraws_on_change_only_while_showing(self):
        watcher = KitWatcher()
        self.show('module=other')
        watcher.poll()
        self.show('module=kitmodule')
        watcher.poll()                      # first look: remembered
        watcher.poll()                      # unchanged
        self.assertEqual(kodi.builtins, [])
        watcher.value = 2
        watcher.poll()
        self.assertEqual(kodi.builtins, ['Container.Refresh'])

    def test_waits_for_dialogs(self):
        watcher = KitWatcher()
        self.show('module=kitmodule')
        watcher.poll()
        watcher.value = 3
        kodi.conditions['System.HasActiveModalDialog'] = True
        watcher.poll()
        self.assertEqual(kodi.builtins, [])
        kodi.conditions['System.HasActiveModalDialog'] = False
        watcher.poll()
        self.assertEqual(kodi.builtins, ['Container.Refresh'])

    def test_own_refresh_is_not_redrawn_again(self):
        watcher = KitWatcher()
        self.show('module=kitmodule')
        watcher.poll()
        watcher.value = 4
        osmc_ui.refresh_folder('kitmodule')  # the folder redrew itself after its own change
        kodi.builtins.clear()
        watcher.poll()
        watcher.poll()
        self.assertEqual(kodi.builtins, [])

    def test_stamp(self):
        fake.state['stamp'] = 12.5
        self.assertEqual(osmc_watcher.actiond_stamp('kit'), 12.5)


class KitEditor(osmc_editor.FieldEditor):
    GROUP = 'kit'
    SECRETS = ('password',)

    def fields(self):
        fields = [osmc_editor.Field('name', 'Name', 'The name', required=True),
                  osmc_editor.Field('proto', 'Type', kind=osmc_editor.CHOICE,
                                    choices=[('smb', 'SMB'), ('nfs', 'NFS')]),
                  osmc_editor.Field('readonly', 'Read only', kind=osmc_editor.BOOL)]
        if self.values.get('proto') == 'smb':
            fields.append(osmc_editor.Field('password', 'Password', kind=osmc_editor.PASSWORD, required=True))
        return fields


DEFAULTS = {'name': '', 'proto': 'nfs', 'readonly': False, 'password': ''}


class EditorTests(Base):

    def labels(self):
        return kodi.calls('select')[-1][1]

    def test_new_entry_check_and_store(self):
        # Name -> type it; Type -> (choice) SMB, which adds Password; Password; Check; Store
        kodi.answer('select', 0, 1, 0, 3, 4, 5)
        kodi.answer('keyboard', 'nas', 'pw')
        fake.state['replies'][('kit', 'check')] = {'ok': True, 'message': 'Mounted fine.'}
        fake.state['replies'][('kit', 'store')] = {'ok': True, 'message': 'Stored.', 'name': 'nas'}
        result = KitEditor('New mount', None, DEFAULTS, kind='mount').edit()
        self.assertEqual(result, 'nas')
        stored = [call for call in fake.state['calls'] if call[1] == 'store'][0][2]
        self.assertEqual(stored, {'kind': 'mount', 'original': None,
                                  'item': {'name': 'nas', 'proto': 'smb', 'readonly': False, 'password': 'pw'}})
        # after choosing SMB the cursor stayed on Type, and the Password row appeared
        selects = kodi.calls('select')
        self.assertEqual(selects[2][0], 'Type')  # the choice dialog
        self.assertEqual(selects[3][1][3], 'Password *:  [COLOR ffd46a6a]Required[/COLOR]')

    def test_store_without_check_asks(self):
        existing = {'name': 'nas', 'proto': 'smb', 'readonly': True, 'has_password': True}
        kodi.answer('select', 5)        # Store at once (fields: 4 + Check, Store)
        kodi.answer('yesno', False)     # no, do not store unchecked
        kodi.answer('select', -1)       # leave (nothing changed: no question)
        editor = KitEditor('Edit mount', None, DEFAULTS, existing, kind='mount')
        self.assertIsNone(editor.edit())
        labels = kodi.calls('select')[0][1]
        self.assertIn('Stored (unchanged)', labels[3])   # the secret is kept, not shown
        self.assertEqual(editor.missing_fields(), [])
        self.assertEqual(editor.payload()['item']['password'], None)
        self.assertEqual(editor.payload()['original'], 'nas')

    def test_discard_asks_when_dirty(self):
        kodi.answer('select', 2, -1, -1)   # toggle Read only, back, (keep editing) back again
        kodi.answer('yesno', False, True)  # keep editing, then discard
        self.assertIsNone(KitEditor('New', None, DEFAULTS, kind='mount').edit())
        self.assertEqual(len(kodi.calls('yesno')), 2)

    def test_check_refuses_missing_fields(self):
        editor = KitEditor('New', None, DEFAULTS, kind='mount')
        self.assertFalse(editor.do_check())
        self.assertIn('Name', kodi.calls('ok')[0][1])
        self.assertEqual(fake.state['calls'], [])

    def test_backend_error_on_store(self):
        kodi.answer('select', 0)
        kodi.answer('keyboard', 'x')
        editor = KitEditor('New', None, DEFAULTS, kind='mount')
        editor.CHECK_ACTION = None
        fake.state['replies'][('kit', 'store')] = FakeActionError('Disk full')
        editor.edit_field(editor.fields()[0])
        self.assertIsNone(editor.do_store())
        self.assertEqual(kodi.calls('ok')[-1], ('Something went wrong', 'Disk full'))


if __name__ == '__main__':
    unittest.main(verbosity=1)
