# -*- coding: utf-8 -*-
"""
    Tests for My OSMC > VPN and VPN on/off on the app.osmc core, end to end without a device:

        a stand-in for osmcvpn-helper  <-  osmc-actiond (real, in a thread),  <-  the real VPN
        (same exec protocol, state in a    group "vpn" from groups.d/vpn.json      module and toggle
         JSON file, calls recorded)                                               on fake Kodi

    and against the real osmcvpn-helper: the group allows exactly its actions (with its own
    locked ones locked), and, as root, osmc-actiond really runs it.

    It uses the sibling packages of the OSMC tree: ../osmc-actiond (daemon and client) and
    ../mediacenter-addon-osmc (osmccommon and its Kodi stubs). build.sh runs it.

        python3 tests/test_vpn_myosmc.py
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
MODULE = os.path.join(FILES, 'usr', 'share', 'kodi', 'addons', 'script.module.osmcsetting.vpn')
TOGGLE = os.path.join(FILES, 'usr', 'share', 'kodi', 'addons', 'script.osmc.vpntoggle')
REAL_HELPER = os.path.join(FILES, 'usr', 'lib', 'nsvpn', 'osmcvpn-helper')
GROUP_FILE = os.path.join(FILES, 'usr', 'lib', 'osmc-actiond', 'groups.d', 'vpn.json')

TMP = tempfile.mkdtemp(prefix='vpn-test-')
os.chmod(TMP, 0o755)
BIN, GROUPS, LIB, DATA = (os.path.join(TMP, name) for name in ('bin', 'groups.d', 'lib', 'data'))
for folder in (BIN, GROUPS, LIB, DATA):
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

FAKE_HELPER = write(os.path.join(LIB, 'fake-osmcvpn-helper'), '''
    #!/usr/bin/python3
    # the exec protocol of osmcvpn-helper, with a small world kept in a JSON file
    import json, sys, time
    STATE, CALLS = %r, %r
    action = sys.argv[1]
    payload = json.loads(sys.stdin.read() or '{}')
    with open(CALLS, 'a') as log:
        log.write(json.dumps([action, payload]) + '\\n')
    with open(STATE) as handle:
        world = json.load(handle)
    profiles, namespaces = world['profiles'], world['namespaces']

    def find(kind, name):
        return next(p for p in profiles if p['kind'] == kind and p['name'] == name)

    def reply(data):
        print(json.dumps(dict(data, ok=True)))

    def fail(error):
        print(json.dumps({'ok': False, 'error': error}))
        sys.exit(1)

    def public(p):
        return dict((k, v) for k, v in p.items() if k not in ('password', 'private_key', 'config'))

    if action == 'version':
        reply({'version': 'fake'})
    elif action == 'list':
        reply({'items': [public(p) for p in profiles if p['kind'] == payload.get('kind')]})
    elif action == 'status':
        active = [{'kind': p['kind'], 'name': p['name'], 'state': p['state']} for p in profiles
                  if p['state'] in ('connected', 'connecting', 'waiting')]
        up = [{'slot': n['slot'], 'label': n['label']} for n in namespaces if n['state'] == 'connected']
        reply({'active': active, 'namespaces': up, 'last': world.get('last'),
               'profiles': [{'kind': p['kind'], 'name': p['name']} for p in profiles]})
    elif action == 'routing_list':
        reply({'items': namespaces, 'profiles': [{'kind': p['kind'], 'name': p['name']} for p in profiles]})
    elif action == 'genkey':
        reply({'private_key': 'GENERATEDprivateKEY' + 'x' * 25, 'public_key': 'PUBLICkey='})
    elif action == 'check':
        if payload['item'].get('name') == 'bad':
            fail('AUTH_FAILED: the server refused the login')
        reply({'message': 'Login worked.'})
    elif action == 'connect':
        for step in (25, 75):
            sys.stderr.write('@progress %%d Connecting\\n' %% step)
            sys.stderr.flush()
            time.sleep(float(world.get('delay', 0.05)))
        for p in profiles:
            p['state'] = 'disconnected'
        find(payload['kind'], payload['name'])['state'] = 'connected'
        world['last'] = {'kind': payload['kind'], 'name': payload['name']}
        reply({'message': 'Connected: %%s' %% payload['name']})
    elif action == 'disconnect':
        for p in profiles:
            p['state'] = 'disconnected'
        reply({'message': 'VPN disconnected'})
    elif action == 'store':
        item = dict(payload['item'], kind=payload['kind'], state='disconnected')
        profiles[:] = [p for p in profiles if not (p['kind'] == payload['kind'] and
                                                  p['name'] in (payload['original'], item['name']))]
        profiles.append(item)
        reply({'message': 'Stored %%s.' %% item['name'], 'name': item['name']})
    elif action == 'delete':
        profiles[:] = [p for p in profiles if not (p['kind'] == payload['kind'] and p['name'] == payload['name'])]
        reply({'message': 'Deleted %%s.' %% payload['name']})
    elif action in ('ns_start', 'ns_stop'):
        ns = next(n for n in namespaces if n['slot'] == payload['slot'])
        ns['state'] = 'connected' if action == 'ns_start' else 'disconnected'
        reply({'message': '%%s %%s.' %% (ns['label'], 'started' if action == 'ns_start' else 'stopped')})
    elif action == 'routing_save':
        ns = dict(payload['namespace'], state='disconnected')
        if ns['slot'] is None:
            ns['slot'] = max([n['slot'] for n in namespaces] + [0]) + 1
        namespaces[:] = [n for n in namespaces if n['slot'] != ns['slot']] + [ns]
        reply({'message': 'Saved %%s.' %% ns['label']})
    elif action == 'routing_delete':
        namespaces[:] = [n for n in namespaces if n['slot'] != payload['slot']]
        reply({'message': 'Deleted.'})
    else:
        fail('Unknown action "%%s"' %% action)
    with open(STATE, 'w') as handle:
        json.dump(world, handle)
''' % (STATE, CALLS), 0o755)

WORLD = {
    'last': None,
    'profiles': [
        {'kind': 'openvpn', 'name': 'work', 'state': 'disconnected', 'remote': 'vpn.example.org:1194',
         'config_name': 'work.ovpn', 'username': 'me', 'dns': True, 'autostart': False, 'has_password': True},
        {'kind': 'wireguard', 'name': 'home', 'state': 'disconnected', 'endpoint': '198.51.100.7:51820',
         'address': '10.8.0.2/32', 'dns': '10.8.0.1', 'peer_public_key': 'PEER=',
         'allowed_ips': '0.0.0.0/0', 'keepalive': '25', 'mtu': '', 'autostart': False,
         'has_private_key': True, 'has_preshared_key': True, 'public_key': 'MINE=', 'iface': 'osmcwg0'},
    ],
    'namespaces': [
        {'slot': 1, 'label': 'Streaming', 'profile': {'kind': 'wireguard', 'name': 'home'},
         'policy': 'only_listed', 'rules': [{'type': 'domain', 'value': 'example.com'}], 'exceptions': [],
         'block_when_down': True, 'autostart': False, 'state': 'disconnected'},
    ],
}

with open(GROUP_FILE, encoding='utf-8') as handle:
    GROUP_DEF = json.load(handle)
write(os.path.join(GROUPS, 'vpn.json'), json.dumps(dict(GROUP_DEF, exec=FAKE_HELPER)))
write(os.path.join(BIN, 'osmc-notify'), '#!/bin/sh\necho "$@" >> %s\n' % NOTIFIED, 0o755)
# the real helper too (a copy, so the files are the test user's own), under another name
shutil.copy(REAL_HELPER, os.path.join(LIB, 'osmcvpn-helper'))
os.chmod(os.path.join(LIB, 'osmcvpn-helper'), 0o755)
write(os.path.join(GROUPS, 'realvpn.json'),
      json.dumps(dict(GROUP_DEF, name='realvpn', exec=os.path.join(LIB, 'osmcvpn-helper'))))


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
kodi.addon('script.module.osmcsetting.vpn', MODULE, 'VPN')
kodi.addon('script.osmc.vpntoggle', TOGGLE, 'VPN on/off')

import osmc_actiond_client as client  # noqa: E402
from osmccommon import osmc_actions  # noqa: E402
from osmcvpn import editor, plugin, routing_editor, toggle, watcher  # noqa: E402
from osmcvpn.osmc.osmc_setting import OSMCSettingClass  # noqa: E402

osmc_actions.POLL_SECONDS = 0.05


def world():
    with open(STATE) as handle:
        return json.load(handle)


def calls(action=None):
    try:
        with open(CALLS) as handle:
            found = [json.loads(line) for line in handle]
    except OSError:
        return []
    return [payload for name, payload in found if name == action] if action else found


class Base(unittest.TestCase):

    def setUp(self):
        kodi.reset()
        with open(STATE, 'w') as handle:
            json.dump(WORLD, handle)
        for path in (CALLS, NOTIFIED):
            if os.path.exists(path):
                os.remove(path)

    def folder(self, **params):
        kodi.directory = None
        plugin.run(4, dict(module='osmcvpn', **params))
        return kodi.directory

    def labels(self):
        return [item.getLabel() for _, item, _ in kodi.directory['items']]


class GroupTests(unittest.TestCase):

    def helper_tables(self):
        with open(REAL_HELPER, encoding='utf-8') as handle:
            tree = ast.parse(handle.read())
        actions = locked = None
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id == 'ACTIONS':
                    actions = set(ast.literal_eval(key) for key in node.value.keys)
                elif node.targets[0].id == 'LOCKED_ACTIONS':
                    locked = set(ast.literal_eval(node.value))
        return actions, locked

    def test_the_group_allows_exactly_the_helpers_actions(self):
        actions, locked = self.helper_tables()
        self.assertEqual(set(GROUP_DEF['actions']), actions)
        self.assertNotIn('*', GROUP_DEF['actions'])
        self.assertEqual(set(a for a, o in GROUP_DEF['actions'].items() if o.get('lock')), locked)

    def test_the_group_file_is_valid(self):
        group = actiond.Group(dict(GROUP_DEF, exec=FAKE_HELPER), GROUP_FILE)
        self.assertEqual(group.kind, 'exec')
        self.assertTrue(group.spec('connect').run_async)
        self.assertIsNone(group.spec('rm_rf'))

    @unittest.skipUnless(os.geteuid() == 0, 'the real helper only runs as root')
    def test_osmc_actiond_runs_the_real_helper(self):
        reply = client.call('realvpn', 'version')
        self.assertTrue(reply['ok'])
        self.assertTrue(reply['version'])
        with self.assertRaises(client.ActionError) as caught:
            client.call('realvpn', 'list', {'kind': 'nonsense'})
        self.assertTrue(str(caught.exception))


class FolderTests(Base):

    def test_my_osmc_entry(self):
        setting = OSMCSettingClass()
        self.assertEqual(setting.short_name, 'VPN')
        self.assertTrue(setting.plugin_folder)
        self.assertTrue(setting.focused_icon.endswith('osmcvpn/osmc/FO_Icon.png'))

    def test_root(self):
        self.folder()
        self.assertEqual(self.labels(), ['OpenVPN  [LIGHT]•  Profiles: 1[/LIGHT]',
                                         'WireGuard  [LIGHT]•  Profiles: 1[/LIGHT]',
                                         'Routing  [LIGHT]•  VPN namespaces: 1[/LIGHT]'])
        self.assertTrue(kodi.directory['items'][0][2])  # folders

    def test_profiles(self):
        self.folder(folder='openvpn')
        url, item, _ = kodi.directory['items'][0]
        self.assertEqual(item.getLabel(), 'work  [LIGHT]•  Disconnected[/LIGHT]')
        self.assertEqual(item.label2, 'vpn.example.org:1194  ·  me')
        self.assertTrue(item.art['icon'].endswith('resources/media/vpn_off.png'))
        self.assertEqual([text for text, _ in item.context], ['Connect', 'Edit', 'Delete'])
        self.assertTrue(url.endswith('module=osmcvpn&kind=openvpn&name=work'))
        self.assertEqual(self.labels()[-1], 'New OpenVPN profile…')

    def test_connect_is_a_job_with_progress(self):
        kodi.answer('select', 0)  # Connect
        self.folder(kind='openvpn', name='work')
        self.assertEqual(kodi.calls('progress')[0][0], 'VPN')
        self.assertIn('Connecting work…', kodi.calls('progress')[0][1])
        self.assertIn(75, [percent for percent, _ in kodi.progress])  # the helper's @progress
        self.assertEqual(kodi.calls('notification')[-1], ('VPN', 'Connected: work'))
        self.assertEqual(world()['profiles'][0]['state'], 'connected')
        self.assertIn('Container.Refresh', kodi.builtins)

    def test_connect_left_running_in_the_background(self):
        data = dict(WORLD, delay=0.4)
        with open(STATE, 'w') as handle:
            json.dump(data, handle)
        kodi.cancel_progress_after = 1
        self.folder(action='connect', kind='openvpn', name='work')
        self.assertIn('background', kodi.calls('notification')[-1][1])
        deadline = time.time() + 10
        while not os.path.exists(NOTIFIED) and time.time() < deadline:
            time.sleep(0.05)
        with open(NOTIFIED) as handle:
            notified = handle.read()
        self.assertIn('--heading VPN', notified)        # osmc-actiond, through osmc-notify
        self.assertIn('Connected: work', notified)

    def test_disconnect(self):
        self.folder(action='disconnect', kind='openvpn', name='work')
        self.assertEqual(kodi.calls('notification')[-1], ('VPN', 'VPN disconnected'))

    def test_delete_asks_twice(self):
        kodi.answer('yesno', True, False)
        self.folder(action='delete', kind='openvpn', name='work')
        self.assertEqual(calls('delete'), [])
        kodi.answer('yesno', True, True)
        self.folder(action='delete', kind='openvpn', name='work')
        self.assertEqual(calls('delete'), [{'kind': 'openvpn', 'name': 'work'}])

    def test_namespaces(self):
        self.folder(folder='routing')
        self.assertEqual(self.labels()[0], 'Streaming  [LIGHT]•  Disconnected[/LIGHT]')
        self.folder(action='connect', slot='1')
        self.assertEqual(calls('ns_start'), [{'slot': 1}])
        self.assertIn('Starting Streaming…', kodi.calls('progress')[0][1])
        self.folder(action='disconnect', slot='1')
        self.assertEqual(calls('ns_stop'), [{'slot': 1}])

    def test_delete_namespace_is_a_job(self):
        kodi.answer('yesno', True)
        self.folder(action='delete', slot='1')
        self.assertEqual(calls('routing_delete'), [{'slot': 1}])
        self.assertIn('Deleting Streaming…', kodi.calls('progress')[0][1])
        self.assertEqual(world()['namespaces'], [])

    def test_helper_errors_are_shown(self):
        with self.assertRaises(client.ActionError):
            client.call('vpn', 'nonsense')  # not in the group: never reaches the helper
        self.assertEqual(calls(), [])
        self.folder(folder='openvpn', kind='x')  # a folder still draws
        self.assertTrue(kodi.directory['succeeded'])


class EditorTests(Base):

    def test_new_openvpn_profile_from_an_ovpn_file(self):
        ovpn = write(os.path.join(DATA, 'office.ovpn'), '''
            client
            remote vpn.office.example 1194
            ca ca.crt
            auth-user-pass
        ''')
        write(os.path.join(DATA, 'ca.crt'), '-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n')
        # rows: Name, .ovpn file, User, Password, Passphrase, DNS, At boot, Check, Store
        kodi.answer('select', 1, 0, 2, 7, 8)   # file (from this device), user, Check, Store
        kodi.answer('browse', ovpn)
        kodi.answer('keyboard', 'me')
        self.assertEqual(editor.ProfileEditor('openvpn').edit(), 'office')
        checked, stored = calls('check')[0], calls('store')[0]
        self.assertEqual(checked, stored)
        item = stored['item']
        self.assertEqual((stored['kind'], stored['original']), ('openvpn', None))
        self.assertEqual((item['name'], item['config_name'], item['username']), ('office', 'office.ovpn', 'me'))
        self.assertIn('<ca>\n-----BEGIN CERTIFICATE-----', item['config'])  # inlined
        self.assertNotIn('import', item)
        self.assertEqual(kodi.calls('ok')[0][0], 'New OpenVPN profile')  # "add a username" note

    def test_existing_openvpn_profile_keeps_its_config_and_password(self):
        existing = world()['profiles'][0]
        kodi.answer('select', 2, 8)            # User, Store
        kodi.answer('keyboard', 'someone')
        kodi.answer('yesno', True)             # store without a check: yes
        self.assertEqual(editor.ProfileEditor('openvpn', existing).edit(), 'work')
        item = calls('store')[0]['item']
        self.assertEqual((item['username'], item['config'], item['password']), ('someone', None, None))
        self.assertEqual(calls('store')[0]['original'], 'work')
        labels = kodi.calls('select')[0][1]
        self.assertIn('Stored (unchanged)', labels[1])  # the .ovpn row
        self.assertIn('Stored (unchanged)', labels[3])  # Password

    def test_wireguard_new_key_pair(self):
        existing = world()['profiles'][1]
        kodi.answer('select', 2, 1, 13)        # Private key, Generate, Store
        kodi.answer('yesno', True)
        self.assertEqual(editor.ProfileEditor('wireguard', existing).edit(), 'home')
        self.assertIn('PUBLICkey=', kodi.calls('ok')[0][1])
        item = calls('store')[0]['item']
        self.assertTrue(item['private_key'].startswith('GENERATED'))
        self.assertIsNone(item['preshared_key'])  # kept
        labels = kodi.calls('select')[-1][1]
        self.assertIn('GENERA…xxxx', labels[2])

    def test_check_failure_is_shown_and_store_asks(self):
        kodi.answer('select', 0, 7, -1)        # Name, Check, leave
        kodi.answer('keyboard', 'bad')
        kodi.answer('yesno', True)             # discard the changes
        self.assertIsNone(editor.ProfileEditor('openvpn', world()['profiles'][0]).edit())
        self.assertEqual(kodi.calls('ok')[0], ('Check failed', 'AUTH_FAILED: the server refused the login'))
        self.assertEqual(calls('store'), [])

    def test_new_namespace(self):
        routing = client.call('vpn', 'routing_list')
        names = [ns['label'] for ns in routing['items']]
        ns_editor = routing_editor.NamespaceEditor(None, routing['profiles'], names)
        # rows: Name, VPN profile, Routing mode, Destinations, Block when down, At boot, Save
        kodi.answer('input', 'Sports')
        kodi.answer('select', 0, 1, 1, 6)      # Name; VPN profile -> the 2nd (WireGuard home); Save
        self.assertEqual(ns_editor.edit(), 'Sports')
        saved = calls('routing_save')[0]['namespace']
        self.assertEqual((saved['label'], saved['profile'], saved['policy']),
                         ('Sports', {'kind': 'wireguard', 'name': 'home'}, 'only_listed'))


class ToggleTests(Base):

    def test_on_with_nothing_used_yet_asks(self):
        kodi.answer('select', 0)
        toggle.run()
        self.assertEqual(calls('connect'), [{'kind': 'openvpn', 'name': 'work'}])
        self.assertEqual(kodi.calls('notification')[-1], ('VPN', 'Connected: work'))

    def test_on_connects_the_last_one_then_off(self):
        data = dict(WORLD, last={'kind': 'namespace', 'slot': 1, 'name': 'Streaming'})
        with open(STATE, 'w') as handle:
            json.dump(data, handle)
        toggle.run()
        self.assertEqual(calls('ns_start'), [{'slot': 1}])
        toggle.run()
        self.assertEqual(calls('ns_stop'), [{'slot': 1}])
        self.assertEqual(kodi.calls('notification')[-1], ('VPN', 'Streaming stopped.'))


class WatcherTests(Base):

    def test_a_job_ending_redraws_the_folder(self):
        kodi.info_labels['Container.FolderPath'] = 'plugin://service.osmc.settings/?module=osmcvpn&folder=openvpn'
        watch = watcher.Watcher()
        watch.INTERVAL = 0
        watch.poll()
        watch.poll()
        self.assertEqual(kodi.builtins, [])
        client.call('vpn', 'disconnect')  # a locked action: osmc-actiond stamps the group
        watch.poll()
        self.assertEqual(kodi.builtins, ['Container.Refresh'])


class PackageTests(unittest.TestCase):

    def test_one_version_everywhere(self):
        with open(os.path.join(FILES, 'DEBIAN', 'control')) as handle:
            version = re.search(r'^Version: (\S+)', handle.read(), re.M).group(1)
        with open(os.path.join(APP, 'app.json')) as handle:
            self.assertEqual(json.load(handle)['application'][0]['version'], version)
        for addon in (MODULE, TOGGLE):
            with open(os.path.join(addon, 'addon.xml')) as handle:
                self.assertIn('version="%s"' % version, handle.read())
        with open(REAL_HELPER, encoding='utf-8') as handle:
            self.assertIn("VERSION = '%s'" % version, handle.read())

    def test_no_sudo_left_in_the_add_ons(self):
        for root, _, names in os.walk(os.path.join(FILES, 'usr', 'share', 'kodi', 'addons')):
            for name in names:
                if name.endswith('.py'):
                    with open(os.path.join(root, name), encoding='utf-8') as handle:
                        self.assertNotIn('sudo', handle.read(), name)
        self.assertFalse(os.path.exists(os.path.join(FILES, 'etc', 'sudoers.d')))

    def test_every_string_id_used_exists(self):
        source = ''
        lib = os.path.join(MODULE, 'resources', 'lib', 'osmcvpn')
        for root, _, names in os.walk(lib):
            for name in names:
                if name.endswith('.py'):
                    with open(os.path.join(root, name), encoding='utf-8') as handle:
                        source += handle.read()
        used = set(int(n) for n in re.findall(r'\b(32[01]\d\d)\b', source))
        self.assertEqual(sorted(used - set(kodistubs.read_strings(MODULE))), [])


if __name__ == '__main__':
    try:
        unittest.main(verbosity=1)
    finally:
        SERVER.shutdown()
        SERVER.server_close()
        shutil.rmtree(TMP, ignore_errors=True)
