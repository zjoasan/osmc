# -*- coding: utf-8 -*-
"""
    Tests for My OSMC > Transmission, end to end without a device:

        fake Transmission RPC  <-  osmc-actiond (real, in a thread) with the "transmission" and
        (HTTP, 409 handshake,      "service" groups, a fake systemctl  <-  the real My OSMC
         Basic auth)                                                       module on fake Kodi

    It uses the sibling packages of the OSMC tree: ../osmc-actiond (daemon and client) and
    ../mediacenter-addon-osmc (osmccommon and its Kodi stubs). build.sh runs it.

        python3 tests/test_transmission.py
"""

import base64
import http.server
import importlib.machinery
import importlib.util
import json
import os
import pwd
import re
import shutil
import sys
import tempfile
import textwrap
import threading
import time
import unittest
import xml.etree.ElementTree as ElementTree

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.normpath(os.path.join(HERE, '..'))
PACKAGES = os.path.normpath(os.path.join(APP, '..'))
ACTIOND = os.path.join(PACKAGES, 'osmc-actiond', 'files')
CORE = os.path.join(PACKAGES, 'mediacenter-addon-osmc')
FILES = os.path.join(APP, 'files')
ADDON = os.path.join(FILES, 'usr', 'share', 'kodi', 'addons', 'script.module.osmcsetting.transmission')
GROUP_MODULE = os.path.join(FILES, 'usr', 'lib', 'transmission-app-osmc', 'actiond-transmission.py')
GROUP_FILE = os.path.join(FILES, 'usr', 'lib', 'osmc-actiond', 'groups.d', 'transmission.json')

TMP = tempfile.mkdtemp(prefix='transmission-test-')
os.chmod(TMP, 0o755)
BIN, GROUPS, LIB = (os.path.join(TMP, name) for name in ('bin', 'groups.d', 'lib'))
for folder in (BIN, GROUPS, LIB):
    os.makedirs(folder, mode=0o755)
SETTINGS = os.path.join(TMP, 'settings.json')
UNIT_STATE = os.path.join(TMP, 'unit-state')
DOWNLOADS = os.path.join(TMP, 'Downloads')
os.makedirs(DOWNLOADS, mode=0o755)

os.environ.update({
    'OSMC_ACTIOND_SOCKET': os.path.join(TMP, 'actiond.sock'),
    'OSMC_ACTIOND_RUN_DIR': os.path.join(TMP, 'run'),
    'OSMC_ACTIOND_STATE_DIR': os.path.join(TMP, 'state'),
    'OSMC_ACTIOND_GROUP_DIRS': GROUPS,
    'OSMC_ACTIOND_TRUSTED_UID': str(os.getuid()),
    'OSMC_ACTIOND_NOTIFY': os.path.join(BIN, 'osmc-notify'),
    'OSMC_ACTIOND_PATH': BIN + ':/usr/sbin:/usr/bin:/sbin:/bin',
    'OSMC_ACTIOND_SOCKET_MODE': '666',
    'TRANSMISSION_SETTINGS': SETTINGS,
})


def write(path, text, mode=0o644):
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(textwrap.dedent(text).lstrip())
    os.chmod(path, mode)
    return path


# ---------------------------------------------------------------------------- fake Transmission

class FakeTransmission(object):
    SESSION_ID = 'abc123session'

    def __init__(self):
        self.reset()

    def reset(self):
        self.password = None            # Basic auth required when set (user osmc)
        self.whitelist_refuses = False
        self.calls = []                 # (method, arguments) that got through
        self.handshakes = 0
        self.session = {'version': '3.00 (bb6b5a062e)', 'rpc-version': 16, 'download-dir': DOWNLOADS,
                        'speed-limit-down': 500, 'speed-limit-down-enabled': True,
                        'speed-limit-up': 50000, 'speed-limit-up-enabled': False,
                        'alt-speed-enabled': False, 'alt-speed-down': 50, 'alt-speed-up': 50,
                        'units': {'speed-bytes': 1000}}
        self.torrents = [
            {'id': 1, 'hashString': 'a' * 40, 'name': 'Big Buck Bunny', 'status': 4, 'error': 0,
             'errorString': '', 'percentDone': 0.452, 'metadataPercentComplete': 1, 'recheckProgress': 0,
             'rateDownload': 1234567, 'rateUpload': 45000, 'eta': 725, 'uploadRatio': 0.35,
             'sizeWhenDone': 1400000000, 'leftUntilDone': 767200000, 'uploadedEver': 220000000,
             'isFinished': False, 'peersConnected': 12, 'peersSendingToUs': 8, 'peersGettingFromUs': 3,
             'downloadDir': DOWNLOADS, 'addedDate': 1700000000, 'queuePosition': 0},
            {'id': 2, 'hashString': 'b' * 40, 'name': 'debian-13.iso', 'status': 0, 'error': 0,
             'errorString': '', 'percentDone': 1.0, 'metadataPercentComplete': 1, 'recheckProgress': 0,
             'rateDownload': 0, 'rateUpload': 0, 'eta': -1, 'uploadRatio': 2.5,
             'sizeWhenDone': 700000000, 'leftUntilDone': 0, 'uploadedEver': 1750000000,
             'isFinished': True, 'peersConnected': 0, 'peersSendingToUs': 0, 'peersGettingFromUs': 0,
             'downloadDir': DOWNLOADS, 'addedDate': 1690000000, 'queuePosition': 1},
            {'id': 3, 'hashString': 'c' * 40, 'name': 'broken', 'status': 0, 'error': 3,
             'errorString': 'No data found! Ensure your drives are connected', 'percentDone': 0.1,
             'metadataPercentComplete': 1, 'recheckProgress': 0, 'rateDownload': 0, 'rateUpload': 0,
             'eta': -1, 'uploadRatio': -1, 'sizeWhenDone': 100, 'leftUntilDone': 90, 'uploadedEver': 0,
             'isFinished': False, 'peersConnected': 0, 'peersSendingToUs': 0, 'peersGettingFromUs': 0,
             'downloadDir': DOWNLOADS, 'addedDate': 1, 'queuePosition': 2},
        ]

    def methods(self, method, args):
        by_id = dict((t['id'], t) for t in self.torrents)
        if method == 'session-get':
            return dict(self.session)
        if method == 'session-stats':
            return {'downloadSpeed': 1234567, 'uploadSpeed': 45000, 'torrentCount': len(self.torrents),
                    'activeTorrentCount': 1, 'pausedTorrentCount': 2}
        if method == 'torrent-get':
            chosen = [by_id[i] for i in args['ids']] if 'ids' in args else self.torrents
            return {'torrents': [dict((k, t[k]) for k in args['fields'] if k in t) for t in chosen]}
        if method in ('torrent-start', 'torrent-stop'):
            for torrent in ([by_id[i] for i in args['ids']] if 'ids' in args else self.torrents):
                torrent['status'] = 4 if method == 'torrent-start' else 0
            return {}
        if method == 'torrent-add':
            if args.get('filename', '').endswith('duplicate'):
                return {'torrent-duplicate': {'id': 1, 'name': 'Big Buck Bunny', 'hashString': 'a' * 40}}
            new = dict(self.torrents[1], id=9, name='Added one', hashString='d' * 40)
            self.torrents.append(new)
            return {'torrent-added': {'id': 9, 'name': 'Added one', 'hashString': 'd' * 40}}
        if method == 'torrent-remove':
            self.torrents = [t for t in self.torrents if t['id'] not in args['ids']]
            return {}
        if method == 'session-set':
            self.session.update(args)
            return {}
        if method == 'free-space':
            return {'path': args['path'], 'size-bytes': 123456789000}
        raise KeyError(method)


FAKE = FakeTransmission()


class RpcHandler(http.server.BaseHTTPRequestHandler):

    def log_message(self, *args):
        pass

    def answer(self, status, body=b'', headers=None):
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        if self.path != '/transmission/rpc':
            return self.answer(404)
        if FAKE.whitelist_refuses:
            return self.answer(403, b'<h1>403: Forbidden</h1>Unauthorized IP Address.')
        if FAKE.password:
            expected = 'Basic ' + base64.b64encode(('osmc:%s' % FAKE.password).encode()).decode()
            if self.headers.get('Authorization') != expected:
                return self.answer(401, b'<h1>401: Unauthorized</h1>')
        if self.headers.get('X-Transmission-Session-Id') != FAKE.SESSION_ID:
            FAKE.handshakes += 1
            return self.answer(409, b'<h1>409: Conflict</h1>',
                               {'X-Transmission-Session-Id': FAKE.SESSION_ID})
        request = json.loads(body)
        FAKE.calls.append((request['method'], request.get('arguments', {})))
        try:
            arguments = FAKE.methods(request['method'], request.get('arguments', {}))
            reply = {'result': 'success', 'arguments': arguments}
        except KeyError:
            reply = {'result': 'method name not recognized'}
        self.answer(200, json.dumps(reply).encode(), {'Content-Type': 'application/json'})


RPC = http.server.ThreadingHTTPServer(('127.0.0.1', 0), RpcHandler)
threading.Thread(target=RPC.serve_forever, daemon=True).start()
RPC_PORT = RPC.server_address[1]


def settings(**changes):
    data = {'rpc-port': RPC_PORT, 'rpc-url': '/transmission/', 'rpc-bind-address': '0.0.0.0',
            'rpc-authentication-required': False, 'rpc-username': 'osmc',
            'rpc-password': '{2a0d0a9f6d0f1d8b9c2a1e5f7c8e9d0a1b2c3d4eQ8xYz1.', 'download-dir': DOWNLOADS}
    data.update(changes)
    write(SETTINGS, json.dumps(data))


# ---------------------------------------------------------------------------- fake systemd, the daemon

write(os.path.join(BIN, 'systemctl'), '''
    #!/bin/sh
    state=%s
    [ -f "$state" ] || echo active > "$state"
    case "$1" in
        show)
            active=$(cat "$state")
            [ -f "$state.user" ] && echo "User=$(cat "$state.user")" || echo "User=osmc"
            echo "ExecStart={ path=/usr/bin/transmission-daemon ; argv[]=/usr/bin/transmission-daemon -f --log-error --allowed *.*.*.* ; ignore_errors=no }"
            echo "ActiveState=$active"; echo "LoadState=loaded"; echo "SubState=running"
            echo "UnitFileState=enabled"; echo "Description=Transmission BitTorrent Daemon" ;;
        start|restart) sleep 0.2; echo active > "$state" ;;
        stop) echo inactive > "$state" ;;
    esac
''' % UNIT_STATE, 0o755)
write(os.path.join(BIN, 'journalctl'), '#!/bin/sh\necho "transmission: ok"\n', 0o755)
write(os.path.join(BIN, 'osmc-notify'), '#!/bin/sh\necho "$@" >> %s/notified\n' % TMP, 0o755)

shutil.copy(GROUP_MODULE, os.path.join(LIB, 'actiond-transmission.py'))
shutil.copy(os.path.join(ACTIOND, 'usr', 'lib', 'osmc-actiond', 'groups', 'service.py'), os.path.join(LIB, 'service.py'))
with open(GROUP_FILE, encoding='utf-8') as handle:
    GROUP_DEF = json.load(handle)
write(os.path.join(GROUPS, 'transmission.json'),
      json.dumps(dict(GROUP_DEF, module=os.path.join(LIB, 'actiond-transmission.py'))))
write(os.path.join(GROUPS, 'service.json'),
      json.dumps({'name': 'service', 'module': os.path.join(LIB, 'service.py')}))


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

# ---------------------------------------------------------------------------- Kodi and the module

sys.path.insert(0, os.path.join(ACTIOND, 'usr', 'lib', 'python3', 'dist-packages'))
sys.path.insert(0, os.path.join(CORE, 'tests'))
sys.path.insert(0, os.path.join(CORE, 'src', 'script.module.osmccommon', 'resources', 'lib'))
sys.path.insert(0, os.path.join(ADDON, 'resources', 'lib'))

import kodistubs  # noqa: E402

kodi = kodistubs.install()
kodi.addon('script.module.osmccommon', os.path.join(CORE, 'src', 'script.module.osmccommon'), 'OSMC Common Code')
kodi.addon('script.module.osmcsetting.transmission', ADDON, 'Transmission')

import osmc_actiond_client as client  # noqa: E402
from osmccommon import osmc_actions  # noqa: E402
from osmctransmission import plugin, texts, watcher  # noqa: E402
from osmctransmission.osmc.osmc_setting import OSMCSettingClass  # noqa: E402

osmc_actions.POLL_SECONDS = 0.05
group = DAEMON.registry.current()['transmission'].module  # the loaded group, for unit tests


class Base(unittest.TestCase):

    def setUp(self):
        FAKE.reset()
        kodi.reset()
        settings()
        write(UNIT_STATE, 'active\n')
        # Transmission "runs as" whoever runs the tests, so the temp download folder is its own
        # (on an OSMC box the osmc user exists and could not write to a folder root made)
        write(UNIT_STATE + '.user', pwd.getpwuid(os.getuid()).pw_name + '\n')
        try:
            client.call('transmission', 'forget_credentials')
        except client.ActionError:
            pass

    def folder(self, **params):
        kodi.directory = None
        plugin.run(7, dict(module='osmctransmission', **params))
        return kodi.directory

    def labels(self, directory=None):
        return [item.getLabel() for _, item, _ in (directory or kodi.directory)['items']]

    def methods(self):
        return [method for method, _ in FAKE.calls]


class GroupTests(Base):

    def test_session_id_handshake_happens_once(self):
        group._sessions.clear()
        client.call('transmission', 'list')
        client.call('transmission', 'list')
        self.assertEqual(FAKE.handshakes, 1)
        self.assertEqual(self.methods()[:4], ['session-get', 'session-stats', 'torrent-get', 'free-space'])

    def test_new_session_id_after_a_restart(self):
        client.call('transmission', 'list')
        FAKE.SESSION_ID = 'new-after-restart'
        try:
            client.call('transmission', 'list')
            self.assertEqual(FAKE.handshakes, 1)
        finally:
            FAKE.SESSION_ID = FakeTransmission.SESSION_ID

    def test_list(self):
        reply = client.call('transmission', 'list')
        self.assertEqual(reply['state'], 'running')
        session = reply['session']
        self.assertEqual(session['free_space'], 123456789000)
        self.assertEqual(session['down_limit'], 500)
        self.assertEqual(session['download_dir_problem'], '')
        first, finished, broken = reply['torrents']
        self.assertEqual((first['state'], first['percent'], first['eta'], first['ratio']), ('downloading', 45.2, 725, 0.35))
        self.assertEqual(first['done'], 1400000000 - 767200000)
        self.assertEqual((finished['state'], finished['eta']), ('finished', None))
        self.assertEqual((broken['state'], broken['ratio']), ('error', None))
        self.assertIn('drives', broken['error'])

    def test_states_without_a_running_daemon(self):
        write(UNIT_STATE, 'inactive\n')
        self.assertEqual(client.call('transmission', 'list')['state'], 'stopped')
        write(UNIT_STATE, 'activating\n')
        self.assertEqual(client.call('transmission', 'list')['state'], 'starting')
        write(UNIT_STATE, 'active\n')
        settings(**{'rpc-port': 1})  # the unit is up, the RPC not yet (its sleep 10)
        self.assertEqual(client.call('transmission', 'list')['state'], 'starting')

    def test_auth_default_then_asked_then_stored(self):
        settings(**{'rpc-authentication-required': True})
        FAKE.password = 'osmc'  # what the App Store entry promises
        self.assertEqual(client.call('transmission', 'list')['state'], 'running')
        FAKE.password = 'secret'
        reply = client.call('transmission', 'list')
        self.assertEqual((reply['state'], reply['username']), ('auth', 'osmc'))
        with self.assertRaises(client.ActionError) as caught:
            client.call('transmission', 'set_credentials', {'username': 'osmc', 'password': 'wrong'})
        self.assertEqual(caught.exception.code, 'auth')
        client.call('transmission', 'set_credentials', {'username': 'osmc', 'password': 'secret'})
        self.assertEqual(client.call('transmission', 'list')['state'], 'running')
        stored = os.path.join(TMP, 'state', 'transmission', 'credentials.json')
        self.assertEqual(oct(os.stat(stored).st_mode & 0o777), '0o600')

    def test_whitelist_refusal_is_explained(self):
        FAKE.whitelist_refuses = True
        reply = client.call('transmission', 'list')
        self.assertEqual(reply['state'], 'forbidden')
        self.assertIn('rpc-whitelist', reply['message'])

    def test_start_stop_remove(self):
        client.call('transmission', 'stop', {'ids': [1]})
        client.call('transmission', 'start', {'all': True})
        reply = client.call('transmission', 'remove', {'ids': [2], 'delete_data': True})
        self.assertEqual(reply['message'], '"debian-13.iso" removed and its files deleted.')
        self.assertIn(('torrent-stop', {'ids': [1]}), FAKE.calls)
        self.assertIn(('torrent-start', {}), FAKE.calls)
        self.assertIn(('torrent-remove', {'ids': [2], 'delete-local-data': True}), FAKE.calls)
        for bad in ({}, {'ids': []}, {'ids': [0]}, {'ids': ['nothex']}, {'ids': [True]}):
            with self.assertRaises(client.ActionError):
                client.call('transmission', 'stop', bad)
        with self.assertRaises(client.ActionError):
            client.call('transmission', 'remove', {'all': True})  # never "remove everything"

    def test_add_uses_the_daemons_own_folder(self):
        reply = client.call('transmission', 'add', {'url': 'magnet:?xt=urn:btih:' + 'e' * 40 + '&dn=x'})
        self.assertEqual(reply['message'], 'Added one added.')
        method, arguments = FAKE.calls[-1]
        self.assertEqual(method, 'torrent-add')
        self.assertNotIn('download-dir', arguments)
        self.assertTrue(client.call('transmission', 'add', {'url': 'https://example.org/duplicate'})['duplicate'])
        for bad in ('file:///etc/shadow', '/home/osmc/x.torrent', 'magnet:?dn=no-hash', 'http://a b'):
            with self.assertRaises(client.ActionError, msg=bad):
                client.call('transmission', 'add', {'url': bad})
        client.call('transmission', 'add', {'metainfo': base64.b64encode(b'd4:infoe').decode()})

    def test_speed_and_alt(self):
        client.call('transmission', 'set_speed', {'down_limited': False, 'up_limit': 300})
        self.assertEqual(FAKE.calls[-1], ('session-set', {'speed-limit-down-enabled': False, 'speed-limit-up': 300}))
        client.call('transmission', 'alt_speed', {'enabled': True})
        self.assertTrue(FAKE.session['alt-speed-enabled'])
        for bad in ({}, {'up_limit': 0}, {'down_limited': 'yes'}, {'up_limit': True}):
            with self.assertRaises(client.ActionError):
                client.call('transmission', 'set_speed', bad)

    @unittest.skipUnless(os.getuid() == 0, 'needs root to look at another user')
    def test_download_folder_the_daemon_user_cannot_write(self):
        write(UNIT_STATE + '.user', 'nobody\n')  # the daemon passes no environment on
        problem = client.call('transmission', 'list')['session']['download_dir_problem']
        self.assertIn('nobody', problem)
        FAKE.session['download-dir'] = '/nowhere/at/all'
        problem = client.call('transmission', 'list')['session']['download_dir_problem']
        self.assertIn('does not exist', problem)

    def test_config_from_the_unit(self):
        class Ctx(object):
            def run(self, cmd, timeout=60):
                return 0, ('User=debian-transmission\nActiveState=active\nLoadState=loaded\nExecStart={ path=/usr/bin/'
                           'transmission-daemon ; argv[]=/usr/bin/transmission-daemon -f -g /etc/td --log-error ; }\n'), ''
        info = group.unit_info(Ctx())
        self.assertEqual((info['user'], info['config_dir'], info['state']), ('debian-transmission', '/etc/td', 'active'))


class FolderTests(Base):

    def test_my_osmc_entry(self):
        setting = OSMCSettingClass()
        self.assertEqual(setting.short_name, 'Transmission')
        self.assertTrue(setting.plugin_folder)
        self.assertTrue(setting.focused_icon.endswith('osmctransmission/osmc/FO_Icon.png'))
        self.assertTrue(os.path.isfile(setting.unfocused_widget))

    def test_root_folder(self):
        directory = self.folder()
        self.assertTrue(directory['succeeded'])
        labels = self.labels()
        self.assertEqual(labels[0], 'Add torrent…')
        self.assertEqual(labels[1], 'Speed  [LIGHT]•  ↓ 1.2 MB/s  •  ↑ 45 kB/s[/LIGHT]')
        self.assertEqual(labels[2], 'Alternative speeds  [LIGHT]•  Off[/LIGHT]')
        self.assertIn('1 downloading', labels[3])
        self.assertIn('with errors', labels[3])
        self.assertEqual(labels[4], 'Big Buck Bunny  [LIGHT]•  45%  •  Downloading[/LIGHT]')  # sorted by name
        self.assertTrue(labels[5].startswith('broken'))
        speed = directory['items'][1][1]
        self.assertEqual(speed.label2, 'Limits: ↓ 500 kB/s  ↑ no limit')
        self.assertIn('123 GB', speed.plot)
        bunny = directory['items'][4][1]
        self.assertEqual(bunny.label2, '↓ 1.2 MB/s  ↑ 45 kB/s  ·  ETA 12 min  ·  Ratio 0.35')
        self.assertEqual(bunny.props['percent'], '45')
        self.assertTrue(bunny.selected)
        self.assertEqual([text for text, _ in bunny.context], ['Pause', 'Remove…', 'Remove and delete files…', 'Details'])
        self.assertTrue(bunny.context[0][1].endswith('action=pause&torrent=1)'))

    def test_stopped_daemon_starts_as_a_job(self):
        write(UNIT_STATE, 'inactive\n')
        self.folder()
        self.assertEqual(self.labels()[0], 'Transmission is not running  [LIGHT]•  Start it[/LIGHT]')
        self.folder(action='service_start')
        self.assertEqual(kodi.calls('progress')[0][0], 'Transmission')
        self.assertEqual(kodi.calls('notification')[-1], ('Transmission', 'Transmission BitTorrent Daemon started.'))
        self.assertIn('Container.Refresh', kodi.builtins)
        self.folder()
        self.assertEqual(self.labels()[0], 'Add torrent…')

    def test_password_flow(self):
        settings(**{'rpc-authentication-required': True})
        FAKE.password = 'secret'
        self.folder()
        self.assertEqual(self.labels(), ['Transmission asks for a password  [LIGHT]•  Enter it…[/LIGHT]'])
        kodi.answer('keyboard', 'osmc', 'secret')
        self.folder(action='password')
        self.assertEqual(kodi.calls('notification')[-1], ('Transmission', 'Password accepted.'))
        self.folder()
        self.assertEqual(self.labels()[0], 'Add torrent…')

    def test_pause_and_resume(self):
        kodi.answer('select', 0)  # Pause
        self.folder(torrent='1')
        self.assertIn(('torrent-stop', {'ids': [1]}), FAKE.calls)
        self.folder(action='resume', torrent='2')
        self.assertIn(('torrent-start', {'ids': [2]}), FAKE.calls)
        self.assertEqual(kodi.calls('notification')[-1], ('Transmission', 'Torrent resumed.'))

    def test_remove_keeps_files_unless_asked_twice(self):
        kodi.answer('yesno', True)
        self.folder(action='remove', torrent='2')
        self.assertIn(('torrent-remove', {'ids': [2], 'delete-local-data': False}), FAKE.calls)
        kodi.answer('yesno', True, False)  # yes remove, no do not delete the files
        self.folder(action='delete', torrent='1')
        self.assertNotIn('torrent-remove', [m for m, a in FAKE.calls if a.get('ids') == [1]])
        kodi.answer('yesno', True, True)
        self.folder(action='delete', torrent='1')
        self.assertIn(('torrent-remove', {'ids': [1], 'delete-local-data': True}), FAKE.calls)

    def test_add(self):
        kodi.answer('keyboard', 'not a link')
        self.folder(action='add')
        self.assertIn('magnet link', kodi.calls('ok')[-1][1])
        kodi.answer('keyboard', 'magnet:?xt=urn:btih:' + 'f' * 40)
        self.folder(action='add')
        self.assertEqual(kodi.calls('notification')[-1], ('Transmission', 'Added one added.'))

    def test_alt_toggle_and_all_menu(self):
        self.folder(action='alt')
        self.assertTrue(FAKE.session['alt-speed-enabled'])
        kodi.answer('select', 1)  # Stop all
        self.folder(action='all')
        self.assertIn(('torrent-stop', {}), FAKE.calls)
        kodi.answer('select', 3)  # Stop Transmission (a job)
        self.folder(action='all')
        with open(UNIT_STATE) as handle:
            self.assertEqual(handle.read().strip(), 'inactive')

    def test_speed_limits_send_only_what_changed(self):
        FAKE.session['speed-limit-up'] = 50000  # beyond the slider: shown at its end, not sent back

        def user_moves_one_slider(addon_id):
            kodi.settings[addon_id]['down_limit'] = 2500

        kodi.open_settings = user_moves_one_slider
        self.folder(action='limits')
        written = kodi.settings['script.module.osmcsetting.transmission']
        self.assertEqual(written['up_limit'], 2000)
        sets = [args for method, args in FAKE.calls if method == 'session-set']
        self.assertEqual(sets, [{'speed-limit-down': 2500}])
        kodi.open_settings = None
        FAKE.calls.clear()
        self.folder(action='limits')
        self.assertEqual([m for m, a in FAKE.calls if m == 'session-set'], [])

    def test_errors_from_the_backend_are_shown(self):
        FAKE.whitelist_refuses = True
        self.folder()
        self.assertIn('rpc-whitelist', kodi.directory['items'][0][1].plot)
        self.folder(action='resume', torrent='1')  # the list fails: nothing to act on
        self.assertIn('Container.Refresh', kodi.builtins)


class WatcherTests(Base):

    def test_redraws_when_a_torrent_moves(self):
        kodi.info_labels['Container.FolderPath'] = 'plugin://service.osmc.settings/?module=osmctransmission'
        watch = watcher.Watcher()
        watch.INTERVAL = 0
        watch.poll()
        watch.poll()
        self.assertEqual(kodi.builtins, [])
        FAKE.torrents[0]['percentDone'] = 0.47
        watch.poll()
        self.assertEqual(kodi.builtins, ['Container.Refresh'])

    def test_speeds_are_compared_coarsely(self):
        self.assertEqual(watcher.coarse(1234567), watcher.coarse(1239999))
        self.assertNotEqual(watcher.coarse(1234567), watcher.coarse(1300000))
        self.assertEqual(watcher.coarse(500), 0)


class TextTests(unittest.TestCase):

    def test_formatting(self):
        self.assertEqual(texts.speed(0), '0 kB/s')
        self.assertEqual(texts.speed(850000), '850 kB/s')
        self.assertEqual(texts.speed(1234567), '1.2 MB/s')
        self.assertEqual(texts.size(123456789000), '123 GB')
        self.assertEqual(texts.size(1400000000), '1.4 GB')
        self.assertEqual([texts.duration(s) for s in (None, 45, 725, 12000, 190000)],
                         [None, '45 s', '12 min', '3 h 20 min', '2 d 4 h'])
        self.assertEqual((texts.ratio('inf'), texts.ratio(None), texts.ratio(0.351)), ('∞', None, '0.35'))
        self.assertEqual((texts.percent(45.2), texts.percent(4.5), texts.percent(100)), ('45%', '4.5%', '100%'))

    def test_every_string_id_used_exists(self):
        source = ''
        for name in ('plugin.py', 'texts.py', 'watcher.py', os.path.join('osmc', 'osmc_setting.py')):
            with open(os.path.join(ADDON, 'resources', 'lib', 'osmctransmission', name), encoding='utf-8') as handle:
                source += handle.read()
        with open(os.path.join(ADDON, 'resources', 'settings.xml'), encoding='utf-8') as handle:
            source += handle.read()
        used = set(int(n) for n in re.findall(r'\b(32[01]\d\d)\b', source))
        known = set(kodistubs.read_strings(ADDON))
        self.assertEqual(sorted(used - known), [])

    def test_settings_match_the_sliders(self):
        root = ElementTree.parse(os.path.join(ADDON, 'resources', 'settings.xml')).getroot()
        found = dict((s.get('id'), s) for s in root.iter('setting'))
        for setting, key, kind, low, high in plugin.SLIDERS:
            self.assertIn(setting, found)
            if kind is int:
                self.assertEqual(int(found[setting].find('constraints/minimum').text), low)
                self.assertEqual(int(found[setting].find('constraints/maximum').text), high)


if __name__ == '__main__':
    try:
        unittest.main(verbosity=1)
    finally:
        SERVER.shutdown()
        SERVER.server_close()
        RPC.shutdown()
        RPC.server_close()
        shutil.rmtree(TMP, ignore_errors=True)
