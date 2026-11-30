# -*- coding: utf-8 -*-
"""
    Tests for My OSMC > Mounts and Shares on the app.osmc core, end to end without a device:

        a stand-in for remotestorage-helper  <-  osmc-actiond (real, in a thread),  <-  the real module
        (same exec protocol, state in a          group "remotestorage" from              (folder, editor,
         JSON file, calls recorded)              groups.d/remotestorage.json              watcher) on fake Kodi

    and against the real remotestorage-helper: the group offers exactly its actions except
    the root-only ones (with its own locked ones locked), and, as root, osmc-actiond really
    runs it. Also the package itself: one version everywhere, no sudo left, the strings.

    It uses the sibling packages of the OSMC tree: ../osmc-actiond (daemon and client) and
    ../mediacenter-addon-osmc (osmccommon and its Kodi stubs). No root needed; build.sh runs it.

        python3 test/test_mounts_and_shares.py
"""

import ast
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
import textwrap
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.normpath(os.path.join(HERE, '..'))
PACKAGES = os.path.normpath(os.path.join(APP, '..'))
ACTIOND = os.path.join(PACKAGES, 'osmc-actiond', 'files')
CORE = os.path.join(PACKAGES, 'mediacenter-addon-osmc')
FILES = os.path.join(APP, 'files')
MODULE = os.path.join(FILES, 'usr', 'share', 'kodi', 'addons', 'script.module.osmcsetting.remotestorage')
LIB = os.path.join(MODULE, 'resources', 'lib', 'osmcremotestorage')
REAL_HELPER = os.path.join(FILES, 'usr', 'lib', 'mounts-and-shares', 'remotestorage-helper')
GROUP_FILE = os.path.join(FILES, 'usr', 'lib', 'osmc-actiond', 'groups.d', 'remotestorage.json')

TMP = tempfile.mkdtemp(prefix='remotestorage-test-')
os.chmod(TMP, 0o755)
BIN, GROUPS, HELPERS, UNITS = (os.path.join(TMP, name) for name in ('bin', 'groups.d', 'lib', 'units'))
for folder in (BIN, GROUPS, HELPERS, UNITS):
    os.makedirs(folder, mode=0o755)
STATE = os.path.join(TMP, 'state.json')
CALLS = os.path.join(TMP, 'calls.jsonl')
NOTIFIED = os.path.join(TMP, 'notified')

os.environ.update({
    'OSMC_ACTIOND_SOCKET': os.path.join(TMP, 'actiond.sock'),
    'OSMC_ACTIOND_RUN_DIR': os.path.join(TMP, 'run'),
    'OSMC_ACTIOND_STATE_DIR': os.path.join(TMP, 'actiond-state'),
    'OSMC_ACTIOND_GROUP_DIRS': GROUPS,
    'OSMC_ACTIOND_TRUSTED_UID': str(os.getuid()),
    'OSMC_ACTIOND_NOTIFY': os.path.join(BIN, 'osmc-notify'),
    'OSMC_ACTIOND_PATH': BIN + ':/usr/sbin:/usr/bin:/sbin:/bin',
    'OSMC_ACTIOND_SOCKET_MODE': '666',
})


def write(path, text, mode=0o644):
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(textwrap.dedent(text).lstrip())
    os.chmod(path, mode)
    return path


# ---------------------------------------------------------------------------- a stand-in helper

FAKE_HELPER = write(os.path.join(HELPERS, 'fake-remotestorage-helper'), '''
    #!/usr/bin/python3
    # the exec protocol of remotestorage-helper, with a small world kept in a JSON file
    import json, sys, time
    STATE, CALLS = %r, %r
    action = sys.argv[1]
    payload = json.loads(sys.stdin.read() or '{}')
    with open(CALLS, 'a') as log:
        log.write(json.dumps([action, payload]) + '\\n')
    with open(STATE) as handle:
        world = json.load(handle)

    def entries(kind):
        return world['mounts' if kind == 'mount' else 'shares']

    def find(kind, name):
        return next((e for e in entries(kind) if e['name'] == name), None)

    def reply(data):
        print(json.dumps(dict(data, ok=True)))

    def fail(error):
        print(json.dumps({'ok': False, 'error': error}))
        sys.exit(1)

    if action == 'version':
        reply({'version': 'fake'})
    elif action == 'list':
        if payload.get('kind') not in ('mount', 'share'):
            fail('Unknown kind "%%s"' %% payload.get('kind'))
        reply({'items': entries(payload['kind']), 'tools': world['tools'][payload['kind']]})
    elif action == 'discover':
        if world.get('discover_fails'):
            fail('Could not list shares: NT_STATUS_LOGON_FAILURE')
        reply({'items': world.get('discover', [])})
    elif action == 'check':
        if payload['item'].get('name') == 'bad':
            fail('mount error(13): Permission denied - check the username, password and the share permissions')
        reply({'message': 'Connected to the server - 3 item(s) visible.', 'warnings': []})
    elif action == 'store':
        kind, item = payload['kind'], dict(payload['item'])
        item.pop('password', None)
        item['state'] = 'mounted' if kind == 'mount' else 'shared'
        entries(kind)[:] = [e for e in entries(kind) if e['name'] not in (payload['original'], item['name'])]
        entries(kind).append(item)
        reply({'message': 'Stored.', 'warnings': [], 'name': item['name']})
    elif action == 'delete':
        entries(payload['kind'])[:] = [e for e in entries(payload['kind']) if e['name'] != payload['name']]
        reply({'message': 'Mount "%%s" removed.' %% payload['name'], 'warnings': []})
    elif action == 'mount':
        mount = find('mount', payload['name'])
        for step, text in ((30, 'Starting the automount'), (50, 'Mounting %%s' %% mount['remote'])):
            sys.stderr.write('@progress %%d %%s\\n' %% (step, text))
            sys.stderr.flush()
            time.sleep(float(world.get('delay', 0.05)))
        if world.get('mount_fails'):
            fail('Could not mount //%%s/%%s: mount error(112): Host is down' %% (mount['server'], mount['remote']))
        mount['state'] = 'mounted'
        mount.pop('error', None)
        reply({'message': 'Mounted at %%s.' %% mount['local']})
    else:
        fail('Unknown action "%%s"' %% action)
    with open(STATE, 'w') as handle:
        json.dump(world, handle)
''' % (STATE, CALLS), 0o755)

WORLD = {
    'tools': {'mount': {'cifs': True, 'nfs': True, 'smbclient': True, 'showmount': True},
              'share': {'smb': True, 'nfs': True}},
    'mounts': [
        {'proto': 'cifs', 'name': 'movies', 'server': 'nas', 'remote': 'Movies', 'local': '/mnt/movies',
         'username': 'kodi', 'domain': '', 'vers': '', 'readonly': False, 'options': '', 'has_password': True,
         'unit': 'mnt-movies', 'state': 'mounted'},
        {'proto': 'nfs', 'name': 'tv', 'server': 'nas', 'remote': '/volume1/tv', 'local': '/mnt/tv',
         'username': '', 'domain': '', 'vers': '4', 'readonly': True, 'options': '', 'has_password': False,
         'unit': 'mnt-tv', 'state': 'failed', 'error': 'mount.nfs: Connection timed out - The server is not responding'},
    ],
    'shares': [
        {'proto': 'smb', 'name': 'Media', 'path': '/home/osmc/Media', 'readonly': False, 'guest': True,
         'users': '', 'comment': 'All media', 'state': 'shared'},
    ],
    'discover': [{'value': 'Movies', 'label': 'Movies'}, {'value': 'Music', 'label': 'Music - all of it'}],
}

with open(GROUP_FILE, encoding='utf-8') as handle:
    GROUP_DEF = json.load(handle)
write(os.path.join(GROUPS, 'remotestorage.json'), json.dumps(dict(GROUP_DEF, exec=FAKE_HELPER)))
write(os.path.join(BIN, 'osmc-notify'), '#!/bin/sh\necho "$@" >> %s\n' % NOTIFIED, 0o755)
# the real helper too (a copy, so the files are the test user's own), under another group name
shutil.copy(REAL_HELPER, os.path.join(HELPERS, 'remotestorage-helper'))
os.chmod(os.path.join(HELPERS, 'remotestorage-helper'), 0o755)
write(os.path.join(GROUPS, 'realremotestorage.json'),
      json.dumps(dict(GROUP_DEF, name='realremotestorage', exec=os.path.join(HELPERS, 'remotestorage-helper'))))


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


actiond = load('osmc_actiond', os.path.join(ACTIOND, 'usr', 'lib', 'osmc-actiond', 'osmc-actiond'))
actiond.log = lambda message: None
SERVER, DAEMON = actiond.build_server(os.environ['OSMC_ACTIOND_SOCKET'], idle_exit=0)
threading.Thread(target=SERVER.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()

sys.path.insert(0, os.path.join(ACTIOND, 'usr', 'lib', 'python3', 'dist-packages'))
sys.path.insert(0, os.path.join(CORE, 'tests'))
sys.path.insert(0, os.path.join(CORE, 'src', 'script.module.osmccommon', 'resources', 'lib'))
sys.path.insert(0, os.path.join(MODULE, 'resources', 'lib'))

import kodistubs  # noqa: E402

kodi = kodistubs.install()
kodi.addon('script.module.osmccommon', os.path.join(CORE, 'src', 'script.module.osmccommon'), 'OSMC Common Code')
kodi.addon('script.module.osmcsetting.remotestorage', MODULE, 'Mounts and Shares')
sys.modules['xbmc'].getIPAddress = lambda: '192.168.1.20'

import osmc_actiond_client as client  # noqa: E402
from osmccommon import osmc_actions  # noqa: E402
from osmcremotestorage import common, editor, plugin, watcher  # noqa: E402
from osmcremotestorage.osmc.osmc_setting import OSMCSettingClass  # noqa: E402

osmc_actions.POLL_SECONDS = 0.05

FOLDER_PATH = 'plugin://service.osmc.settings/?module=osmcremotestorage&folder=mounts'


def world():
    with open(STATE) as handle:
        return json.load(handle)


def set_world(**changes):
    with open(STATE, 'w') as handle:
        json.dump(dict(WORLD, **changes), handle)


def calls(action=None):
    try:
        with open(CALLS) as handle:
            found = [json.loads(line) for line in handle]
    except OSError:
        return []
    return [payload for name, payload in found if name == action] if action else found


def helper_tables():
    with open(REAL_HELPER, encoding='utf-8') as handle:
        tree = ast.parse(handle.read())
    tables = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name == 'ACTIONS':
                tables[name] = set(ast.literal_eval(key) for key in node.value.keys)
            elif name in ('LOCKED_ACTIONS', 'ROOT_ONLY_ACTIONS'):
                tables[name] = set(ast.literal_eval(node.value))
    return tables


class Base(unittest.TestCase):

    def setUp(self):
        kodi.reset()
        set_world()
        for path in (CALLS, NOTIFIED):
            if os.path.exists(path):
                os.remove(path)

    def folder(self, **params):
        kodi.directory = None
        plugin.run(4, dict(module='osmcremotestorage', **params))
        return kodi.directory

    def labels(self):
        return [item.getLabel() for _, item, _ in kodi.directory['items']]

    def item(self, kind, name):
        return next(e for e in world()['mounts' if kind == 'mount' else 'shares'] if e['name'] == name)


# ---------------------------------------------------------------------------- the action group

class GroupTests(unittest.TestCase):

    def test_the_group_offers_the_helpers_actions_except_the_root_only_ones(self):
        tables = helper_tables()
        root_only = tables['ROOT_ONLY_ACTIONS']
        self.assertEqual(root_only, {'notify_failures', 'migrate'})
        self.assertEqual(set(GROUP_DEF['actions']), tables['ACTIONS'] - root_only)
        self.assertNotIn('*', GROUP_DEF['actions'])
        self.assertEqual(set(a for a, o in GROUP_DEF['actions'].items() if o.get('lock')),
                         tables['LOCKED_ACTIONS'] - root_only)

    def test_the_group_file_is_valid(self):
        group = actiond.Group(dict(GROUP_DEF, exec=FAKE_HELPER), GROUP_FILE)
        self.assertEqual(group.kind, 'exec')
        self.assertTrue(group.spec('mount').run_async)
        self.assertFalse(group.spec('store').run_async)
        for action in ('migrate', 'notify_failures', 'rm_rf'):
            self.assertIsNone(group.spec(action))
        self.assertTrue(os.path.basename(GROUP_DEF['notify']['icon']) == 'icon.png')
        self.assertTrue(os.path.isfile(os.path.join(MODULE, 'resources', 'media', 'icon.png')))

    def test_the_backend_waits_at_least_as_long_as_the_module_does(self):
        actions = GROUP_DEF['actions']
        self.assertGreaterEqual(actions['check']['timeout'], editor.EntryEditor.CHECK_TIMEOUT)
        self.assertGreaterEqual(actions['store']['timeout'], editor.EntryEditor.STORE_TIMEOUT)

    def test_root_only_actions_never_reach_the_helper(self):
        set_world()
        for action in ('migrate', 'notify_failures', 'nonsense'):
            with self.assertRaises(client.ActionError) as caught:
                client.call('remotestorage', action)
            self.assertEqual(caught.exception.code, 'not_found')
        self.assertEqual(calls(), [])

    @unittest.skipUnless(os.geteuid() == 0, 'the real helper only runs as root')
    def test_osmc_actiond_runs_the_real_helper(self):
        reply = client.call('realremotestorage', 'version')
        with open(REAL_HELPER, encoding='utf-8') as handle:
            version = re.search(r"^VERSION = '([^']+)'", handle.read(), re.M).group(1)
        self.assertEqual(reply['version'], version)
        with self.assertRaises(client.ActionError) as caught:
            client.call('realremotestorage', 'list', {'kind': 'nonsense'})
        self.assertIn('Unknown kind', str(caught.exception))


# ---------------------------------------------------------------------------- the folder

class FolderTests(Base):

    def test_my_osmc_entry(self):
        setting = OSMCSettingClass()
        self.assertEqual(setting.short_name, 'Mounts and Shares')
        self.assertTrue(setting.plugin_folder)
        self.assertTrue(setting.focused_icon.endswith('osmcremotestorage/osmc/FO_Icon.png'))

    def test_root(self):
        self.folder()
        self.assertEqual(self.labels(), [
            'Mounts  [LIGHT]•  1 mounted  •  [COLOR %s]1 failed[/COLOR][/LIGHT]' % common.COLOUR_ERROR,
            'Shares  [LIGHT]•  1 shared[/LIGHT]'])
        url, item, is_folder = kodi.directory['items'][0]
        self.assertTrue(is_folder)
        self.assertTrue(url.endswith('module=osmcremotestorage&folder=mounts'))
        self.assertTrue(item.art['icon'].endswith('osmcremotestorage/osmc/FO_Icon.png'))
        self.assertEqual(kodi.directory['category'], 'Mounts and Shares')

    def test_mounts(self):
        self.folder(folder='mounts')
        url, item, _ = kodi.directory['items'][0]
        self.assertEqual(item.getLabel(), 'movies  [LIGHT]•  Mounted[/LIGHT]')
        self.assertEqual(item.label2, 'SMB  ·  //nas/Movies  ·  /mnt/movies')
        self.assertTrue(item.selected)
        self.assertEqual([text for text, _ in item.context], ['Edit', 'Delete'])
        self.assertTrue(url.endswith('module=osmcremotestorage&kind=mount&name=movies'))
        self.assertIn('[B]Username[/B][CR]kodi', item.plot)

        _, failed, _ = kodi.directory['items'][1]
        self.assertIn('Failed', failed.getLabel())
        self.assertEqual(failed.label2, 'NFS  ·  nas:/volume1/tv  ·  /mnt/tv  ·  read-only')
        self.assertEqual([text for text, _ in failed.context], ['Mount now', 'Edit', 'Delete'])
        self.assertIn('RunPlugin(plugin://service.osmc.settings/?module=osmcremotestorage&action=mount',
                      failed.context[0][1])
        self.assertIn('Connection timed out', failed.plot)
        self.assertIn('[B]Read-only[/B][CR]Yes', failed.plot)
        self.assertEqual(self.labels()[-1], 'New mount…')

    def test_shares(self):
        self.folder(folder='shares')
        _, item, _ = kodi.directory['items'][0]
        self.assertEqual(item.getLabel(), 'Media  [LIGHT]•  Shared[/LIGHT]')
        self.assertEqual(item.label2, 'Samba  ·  /home/osmc/Media')
        self.assertIn('[B]Guest access[/B][CR]Yes', item.plot)
        self.assertNotIn('Allowed users', item.plot)
        self.assertEqual(self.labels()[-1], 'New share…')

    def test_mount_now_is_a_job_with_progress(self):
        kodi.answer('select', 0)  # tv: Mount now
        self.folder(kind='mount', name='tv')
        self.assertEqual(kodi.calls('select')[0], ('tv', ['Mount now', 'Edit', 'Delete']))
        self.assertEqual(calls('mount'), [{'name': 'tv'}])
        heading, message = kodi.calls('progress')[0]
        self.assertEqual(heading, 'Mounts and Shares')
        self.assertIn('Mounting tv…', message)
        self.assertIn(50, [percent for percent, _ in kodi.progress])          # the helper's @progress
        self.assertTrue(any('Mounting /volume1/tv' in text for _, text in kodi.progress))
        self.assertEqual(kodi.calls('notification')[-1], ('Mounts and Shares', 'Mounted at /mnt/tv.'))
        self.assertEqual(self.item('mount', 'tv')['state'], 'mounted')
        self.assertIn('Container.Refresh', kodi.builtins)

    def test_mount_now_failure_is_shown(self):
        set_world(mount_fails=True)
        self.folder(action='mount', kind='mount', name='tv')
        heading, text = kodi.calls('ok')[-1]
        self.assertEqual(heading, 'Mounts and Shares')
        self.assertIn('Host is down', text)
        self.assertIn('Container.Refresh', kodi.builtins)  # it may show as failed now

    def test_mount_now_left_running_in_the_background(self):
        set_world(delay=0.4)
        kodi.cancel_progress_after = 1
        self.folder(action='mount', kind='mount', name='tv')
        self.assertIn('background', kodi.calls('notification')[-1][1])
        deadline = time.time() + 10
        while not os.path.exists(NOTIFIED) and time.time() < deadline:
            time.sleep(0.05)
        with open(NOTIFIED) as handle:
            notified = handle.read()
        self.assertIn('--heading Mounts and Shares', notified)   # osmc-actiond, through osmc-notify
        self.assertIn('Mounted at /mnt/tv.', notified)

    def test_delete_asks_twice(self):
        kodi.answer('yesno', True, False)
        self.folder(action='delete', kind='mount', name='movies')
        self.assertEqual(calls('delete'), [])
        self.assertIn('will be unmounted', kodi.calls('yesno')[1][1])
        kodi.answer('yesno', True, True)
        self.folder(action='delete', kind='mount', name='movies')
        self.assertEqual(calls('delete'), [{'kind': 'mount', 'name': 'movies'}])
        self.assertEqual(kodi.calls('notification')[-1], ('Deleted', 'Mount "movies" removed.'))
        self.assertEqual([m['name'] for m in world()['mounts']], ['tv'])

    def test_an_entry_gone_meanwhile_just_redraws(self):
        self.folder(action='edit', kind='mount', name='nothere')
        self.assertEqual(kodi.calls('select'), [])
        self.assertIn('Container.Refresh', kodi.builtins)

    def test_without_the_backend_the_folder_says_so(self):
        saved = client.SOCKET_PATH
        client.SOCKET_PATH = os.path.join(TMP, 'missing.sock')
        try:
            self.folder(folder='mounts')
        finally:
            client.SOCKET_PATH = saved
        self.assertFalse(kodi.directory['succeeded'])
        heading, text = kodi.calls('ok')[0]
        self.assertEqual(heading, 'Mounts and Shares')
        self.assertIn('osmc-actiond', text)


# ---------------------------------------------------------------------------- the editor

class EditorTests(Base):

    def tools(self, kind):
        return WORLD['tools'][kind]

    def test_new_smb_mount_with_browse_server(self):
        # rows: Type, Name, Server, Share, Mount point, Username, Version, Read-only, Options, Check, Store
        kodi.answer('select', 1, 2, 3, 0, 1, 9, 10)  # Name, Server, Share > Browse server > Music, Check, Store
        kodi.answer('keyboard', 'Movies', 'nas')
        self.assertEqual(editor.EntryEditor('mount', tools=self.tools('mount')).edit(), 'Movies')
        self.assertEqual(calls('discover')[0], {'proto': 'cifs', 'server': 'nas', 'username': '', 'domain': '',
                                                'password': '', 'original': None})
        self.assertEqual(kodi.calls('select')[4], ('Choose a share', ['Movies', 'Music - all of it']))
        checked, stored = calls('check')[0], calls('store')[0]
        self.assertEqual(checked, stored)
        self.assertEqual(stored, {'kind': 'mount', 'original': None, 'item': {
            'proto': 'cifs', 'name': 'Movies', 'server': 'nas', 'remote': 'Music', 'local': '/mnt/movies',
            'username': '', 'vers': '', 'readonly': False, 'options': '', 'password': '', 'domain': ''}})
        self.assertEqual(kodi.calls('notification')[0][0], 'Check passed')
        self.assertEqual(kodi.calls('yesno'), [])  # checked: stored without asking

    def test_existing_mount_keeps_its_password(self):
        existing = self.item('mount', 'movies')
        # rows: Type, Name, Server, Share, Mount point, Username, Password, Domain, Version, Read-only,
        #       Options, Check, Store
        kodi.answer('select', 9, 12)       # Read-only, Store
        kodi.answer('yesno', True)         # store without a check
        self.assertEqual(editor.EntryEditor('mount', existing, self.tools('mount')).edit(), 'movies')
        stored = calls('store')[0]
        self.assertEqual((stored['original'], stored['item']['readonly']), ('movies', True))
        self.assertIsNone(stored['item']['password'])  # kept
        labels = kodi.calls('select')[0][1]
        self.assertEqual(labels[0], 'Type *:  SMB / CIFS')
        self.assertIn('Stored (unchanged)', labels[6])
        self.assertEqual(labels[8], 'Protocol version:  Automatic')
        self.assertEqual(kodi.calls('select')[0][0], 'Edit mount')

    def test_a_guest_mount_keeps_no_password(self):
        existing = self.item('mount', 'movies')
        kodi.answer('select', 5, 10)       # Username (cleared), then Store (rows shrank)
        kodi.answer('keyboard', '')
        kodi.answer('yesno', True)
        editor.EntryEditor('mount', existing, self.tools('mount')).edit()
        item = calls('store')[0]['item']
        self.assertEqual((item['username'], item['password'], item['domain']), ('', '', ''))
        self.assertEqual(len(kodi.calls('select')[1][1]), 11)  # Password and Domain rows gone

    def test_type_change_and_missing_tools(self):
        tools = {'cifs': True, 'nfs': False, 'smbclient': True, 'showmount': False}
        kodi.answer('select', 0, 1, 3, -1)  # Type > NFS, Export path (typed: no showmount), leave
        kodi.answer('keyboard', '/volume1/video')
        kodi.answer('yesno', True)          # discard the changes
        self.assertIsNone(editor.EntryEditor('mount', tools=tools).edit())
        rows = kodi.calls('select')[2][1]
        self.assertIn('needs nfs-common', rows[0])
        self.assertEqual(rows[3], 'Export path *:  [COLOR %s]Required[/COLOR]' % common.COLOUR_ERROR)
        self.assertIn('Protocol version:  4', rows)   # NFS picks its default version
        self.assertNotIn('Username', ' '.join(rows))
        self.assertEqual(kodi.calls('keyboard')[0][0], 'Export path')
        self.assertEqual(kodi.calls('yesno')[0][1], 'Discard your changes?')
        self.assertEqual(calls(), [])

    def test_check_failure_is_shown_and_nothing_is_stored(self):
        existing = self.item('mount', 'movies')
        kodi.answer('select', 1, 11, -1)    # Name, Check, leave
        kodi.answer('keyboard', 'bad')
        kodi.answer('yesno', True)          # discard
        entry_editor = editor.EntryEditor('mount', existing, self.tools('mount'))
        self.assertIsNone(entry_editor.edit())
        heading, text = kodi.calls('ok')[0]
        self.assertEqual(heading, 'Check failed')
        self.assertIn('Permission denied', text)
        self.assertEqual(calls('store'), [])
        self.assertIn('Check failed', entry_editor.status[0])  # shown under the Check row

    def test_discover_failure_falls_back_to_typing(self):
        set_world(discover_fails=True)
        existing = self.item('mount', 'movies')
        kodi.answer('select', 3, 0, -1)     # Share > Browse server, (fails, typed), leave
        kodi.answer('keyboard', 'Films')
        kodi.answer('yesno', True)
        editor.EntryEditor('mount', existing, self.tools('mount')).edit()
        heading, text = kodi.calls('ok')[0]
        self.assertEqual(heading, 'Something went wrong')
        self.assertIn('NT_STATUS_LOGON_FAILURE', text)
        self.assertIsNone(calls('discover')[0]['password'])  # the stored one is used by the helper
        self.assertEqual(calls('discover')[0]['original'], 'movies')

    def test_new_samba_share_from_a_folder(self):
        # rows: Type, Name, Folder, Read-only, Guest, Allowed users, Comment, Check, Store
        kodi.answer('select', 1, 2, 0, 4, 7)  # Name, Folder > Browse, Guest on, Store (rows shrank)
        kodi.answer('keyboard', 'Media2')
        kodi.answer('browse', '/home/osmc/Music/')
        kodi.answer('yesno', True)
        self.assertEqual(editor.EntryEditor('share', tools=self.tools('share')).edit(), 'Media2')
        self.assertEqual(calls('store')[0], {'kind': 'share', 'original': None, 'item': {
            'proto': 'smb', 'name': 'Media2', 'path': '/home/osmc/Music', 'readonly': False, 'guest': True,
            'comment': ''}})

    def test_new_nfs_share_suggests_the_subnet(self):
        editor_ = editor.EntryEditor('share', tools=self.tools('share'))
        self.assertEqual(editor_.values['clients'], '192.168.1.0/24')

    def test_editing_from_the_folder_redraws_it(self):
        kodi.answer('select', 0, 12)        # entry menu (mounted: Edit, Delete): Edit; editor: Store
        kodi.answer('yesno', True)
        self.folder(kind='mount', name='movies')
        self.assertEqual(calls('store')[0]['original'], 'movies')
        self.assertIn('Container.Refresh', kodi.builtins)


# ---------------------------------------------------------------------------- the folder watcher

class WatcherTests(Base):

    def setUp(self):
        super(WatcherTests, self).setUp()
        self.saved = watcher.UNIT_DIR, watcher.STATE_FILES
        watcher.UNIT_DIR = UNITS
        watcher.STATE_FILES = (os.path.join(TMP, 'smb-remotestorage.conf'),)
        for name in os.listdir(UNITS):
            os.remove(os.path.join(UNITS, name))
        kodi.info_labels['Container.FolderPath'] = FOLDER_PATH
        self.watch = watcher.Watcher()
        self.watch.INTERVAL = 0

    def tearDown(self):
        watcher.UNIT_DIR, watcher.STATE_FILES = self.saved

    def settle(self):
        self.watch.poll()
        self.watch.poll()
        self.assertEqual(kodi.builtins, [])

    def test_a_change_through_the_backend_redraws_the_folder(self):
        self.settle()
        client.call('remotestorage', 'delete', {'kind': 'mount', 'name': 'tv'})  # locked: stamps the group
        self.watch.poll()
        self.assertEqual(kodi.builtins, ['Container.Refresh'])

    def test_a_managed_unit_appearing_redraws_it(self):
        write(os.path.join(UNITS, 'mnt-other.mount'), '[Mount]\nWhere=/mnt/other\n')  # not ours
        self.settle()
        write(os.path.join(UNITS, 'mnt-films.mount'),
              '# Managed by script.module.osmcsetting.remotestorage (My OSMC > Mounts and Shares)\n')
        self.watch.poll()
        self.assertEqual(kodi.builtins, ['Container.Refresh'])
        self.assertEqual(self.watch.units, ('mnt-films.mount', 'mnt-films.automount'))

    def test_a_change_made_from_the_folder_is_not_redrawn_twice(self):
        self.settle()
        client.call('remotestorage', 'delete', {'kind': 'mount', 'name': 'tv'})
        common.refresh_folder()             # what the folder does after its own change
        self.watch.poll()
        self.assertEqual(kodi.builtins, ['Container.Refresh'])

    def test_not_while_a_dialog_is_open_nor_for_other_folders(self):
        self.settle()
        kodi.conditions['System.HasActiveModalDialog'] = True
        client.call('remotestorage', 'delete', {'kind': 'mount', 'name': 'tv'})
        self.watch.poll()
        self.assertEqual(kodi.builtins, [])
        kodi.conditions['System.HasActiveModalDialog'] = False
        self.watch.poll()
        self.assertEqual(kodi.builtins, ['Container.Refresh'])
        kodi.info_labels['Container.FolderPath'] = 'plugin://service.osmc.settings/?module=osmcvpn'
        client.call('remotestorage', 'delete', {'kind': 'share', 'name': 'Media'})
        self.watch.poll()
        self.assertEqual(kodi.builtins, ['Container.Refresh'])


# ---------------------------------------------------------------------------- the package

class PackageTests(unittest.TestCase):

    @staticmethod
    def read(*parts):
        with open(os.path.join(APP, *parts), encoding='utf-8') as handle:
            return handle.read()

    def version(self):
        return re.search(r'^Version: (\S+)', self.read('files', 'DEBIAN', 'control'), re.M).group(1)

    def test_one_version_everywhere(self):
        version = self.version()
        self.assertEqual(json.loads(self.read('app.json'))['application'][0]['version'], version)
        with open(os.path.join(MODULE, 'addon.xml'), encoding='utf-8') as handle:
            self.assertIn('version="%s"' % version, handle.read())
        with open(REAL_HELPER, encoding='utf-8') as handle:
            self.assertIn("VERSION = '%s'" % version, handle.read())

    def test_on_the_core_without_sudo(self):
        control = self.read('files', 'DEBIAN', 'control')
        depends = re.search(r'^Depends: (.*)$', control, re.M).group(1)
        for needed in ('osmc-actiond (>= 1.0.0)', 'mediacenter-addon-osmc (>= 3.0.808)', 'osmc-addon-ctl'):
            self.assertIn(needed, depends)
        self.assertNotIn('sudo', depends)
        self.assertFalse(os.path.exists(os.path.join(FILES, 'etc', 'sudoers.d')))
        self.assertNotIn('sudoers', self.read('files', 'DEBIAN', 'conffiles'))
        rm_conffile = 'dpkg-maintscript-helper rm_conffile /etc/sudoers.d/mounts-and-shares 2.1.0~ -- "$@"'
        for script in ('preinst', 'postinst', 'postrm'):
            self.assertIn(rm_conffile, self.read('files', 'DEBIAN', script), script)
        self.assertFalse(os.path.exists(os.path.join(LIB, 'helper_client.py')))
        for root, _, names in os.walk(os.path.join(MODULE)):
            for name in names:
                if name.endswith('.py'):
                    with open(os.path.join(root, name), encoding='utf-8') as handle:
                        self.assertNotIn('sudo', handle.read(), name)

    def test_strings(self):
        source = ''
        for root, _, names in os.walk(LIB):
            for name in names:
                if name.endswith('.py'):
                    with open(os.path.join(root, name), encoding='utf-8') as handle:
                        source += handle.read()
        used = set(int(n) for n in re.findall(r'\b(32[01]\d\d)\b', source))
        defined = set(kodistubs.read_strings(MODULE))
        self.assertEqual(sorted(used - defined), [], 'used but not in strings.po')
        self.assertEqual(sorted(defined - used), [], 'in strings.po but unused (the core has it?)')

    def test_layout(self):
        for path in ('Makefile', 'build.sh', 'app.json', 'files/DEBIAN/control', 'doc/README.md',
                     'test/test_helper.py', 'test/test_mounts_and_shares.py'):
            self.assertTrue(os.path.exists(os.path.join(APP, path)), path)
        self.assertFalse(os.path.exists(os.path.join(APP, 'tests')))
        self.assertTrue(os.path.isfile(os.path.join(MODULE, 'LICENSES', 'GPL-2.0-or-later')))


if __name__ == '__main__':
    try:
        unittest.main(verbosity=1)
    finally:
        SERVER.shutdown()
        SERVER.server_close()
        shutil.rmtree(TMP, ignore_errors=True)
