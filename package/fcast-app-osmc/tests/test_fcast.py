# -*- coding: utf-8 -*-
"""
    Tests for My OSMC > FCast, end to end without a device:

        fake osmc-addon-ctl, avahi folder  <-  osmc-actiond (real, in a thread) with the
        and a socket playing the receiver       "fcast" group  <-  the real My OSMC module
                                                                    on fake Kodi

    It uses the sibling packages of the OSMC tree: ../osmc-actiond (daemon and client) and
    ../mediacenter-addon-osmc (osmccommon and its Kodi stubs). build.sh runs it.

        python3 tests/test_fcast.py
"""

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import textwrap
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.normpath(os.path.join(HERE, '..'))
PACKAGES = os.path.normpath(os.path.join(APP, '..'))
ACTIOND = os.path.join(PACKAGES, 'osmc-actiond', 'files')
CORE = os.path.join(PACKAGES, 'mediacenter-addon-osmc')
FILES = os.path.join(APP, 'files')
MODULE_ADDON = os.path.join(FILES, 'usr', 'share', 'kodi', 'addons', 'script.module.osmcsetting.fcast')
RECEIVER_ADDON = os.path.join(FILES, 'usr', 'share', 'kodi', 'addons', 'service.fcast.receiver')
AVAHI_TEMPLATE = os.path.join(FILES, 'usr', 'share', 'fcast-app-osmc', 'avahi', 'fcast-osmc.service')

TMP = tempfile.mkdtemp(prefix='fcast-test-')
os.chmod(TMP, 0o755)
BIN, GROUPS, LIB, AVAHI = (os.path.join(TMP, name) for name in ('bin', 'groups.d', 'lib', 'avahi/services'))
for folder in (BIN, GROUPS, LIB, AVAHI):
    os.makedirs(folder, mode=0o755)
CTL_STATE = os.path.join(TMP, 'ctl-state')       # "enabled" or "disabled"
CTL_QUEUE = os.path.join(TMP, 'ctl-queue')       # present: osmc-addon-ctl queues (exit 4)
RELOADS = os.path.join(TMP, 'reloads')


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


PORT = free_port()
os.environ.update({
    'OSMC_ACTIOND_SOCKET': os.path.join(TMP, 'actiond.sock'),
    'OSMC_ACTIOND_RUN_DIR': os.path.join(TMP, 'run'),
    'OSMC_ACTIOND_STATE_DIR': os.path.join(TMP, 'state'),
    'OSMC_ACTIOND_GROUP_DIRS': GROUPS,
    'OSMC_ACTIOND_TRUSTED_UID': str(os.getuid()),
    'OSMC_ACTIOND_NOTIFY': os.path.join(BIN, 'osmc-notify'),
    'OSMC_ACTIOND_PATH': BIN + ':/usr/sbin:/usr/bin:/sbin:/bin',
    'OSMC_ACTIOND_SOCKET_MODE': '666',
    'OSMC_ADDON_CTL': os.path.join(BIN, 'osmc-addon-ctl'),
    'FCAST_AVAHI_SRC': AVAHI_TEMPLATE,
    'FCAST_AVAHI_DST': os.path.join(AVAHI, 'fcast-osmc.service'),
    'FCAST_PORT': str(PORT),
})
AVAHI_FILE = os.environ['FCAST_AVAHI_DST']


def write(path, text, mode=0o644):
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(textwrap.dedent(text).lstrip())
    os.chmod(path, mode)
    return path


write(os.path.join(BIN, 'osmc-addon-ctl'), '''
    #!/bin/sh
    state=%s; queue=%s
    [ "$2" = service.fcast.receiver ] || { echo "error: unexpected add-on $2" >&2; exit 3; }
    case "$1" in
        status) [ "$(cat "$state" 2>/dev/null)" = enabled ] && { echo "$2: enabled"; exit 0; }
                echo "$2: disabled"; exit 1 ;;
        enable|disable) [ -f "$queue" ] && { echo "$1 $2: queued" >&2; exit 4; }
                echo "$1d" > "$state"; echo "$2: $1d" >&2; exit 0 ;;
    esac
    exit 3
''' % (CTL_STATE, CTL_QUEUE), 0o755)
write(os.path.join(BIN, 'systemctl'), '#!/bin/sh\necho "$@" >> %s\n' % RELOADS, 0o755)
shutil.copy(os.path.join(FILES, 'usr', 'lib', 'fcast-app-osmc', 'actiond-fcast.py'), os.path.join(LIB, 'actiond-fcast.py'))
with open(os.path.join(FILES, 'usr', 'lib', 'osmc-actiond', 'groups.d', 'fcast.json'), encoding='utf-8') as handle:
    GROUP_DEF = json.load(handle)
write(os.path.join(GROUPS, 'fcast.json'), json.dumps(dict(GROUP_DEF, module=os.path.join(LIB, 'actiond-fcast.py'))))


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
GROUP = DAEMON.registry.current()['fcast'].module
GROUP.LISTEN_WAIT = 0.3

sys.path.insert(0, os.path.join(ACTIOND, 'usr', 'lib', 'python3', 'dist-packages'))
sys.path.insert(0, os.path.join(CORE, 'tests'))
sys.path.insert(0, os.path.join(CORE, 'src', 'script.module.osmccommon', 'resources', 'lib'))
sys.path.insert(0, os.path.join(MODULE_ADDON, 'resources', 'lib'))

import kodistubs  # noqa: E402

kodi = kodistubs.install()
kodi.addon('script.module.osmccommon', os.path.join(CORE, 'src', 'script.module.osmccommon'), 'OSMC Common Code')
kodi.addon('script.module.osmcsetting.fcast', MODULE_ADDON, 'FCast')
kodi.addon('service.fcast.receiver', RECEIVER_ADDON, 'FCast Receiver')

import xbmc  # noqa: E402  (the stub)

import osmc_actiond_client as client  # noqa: E402
from osmcfcast import plugin, watcher  # noqa: E402
from osmcfcast.osmc.osmc_setting import OSMCSettingClass  # noqa: E402

watcher.PORT = PORT


def kodi_jsonrpc(request):
    try:
        with open(CTL_STATE) as handle:
            enabled = handle.read().strip() == 'enabled'
    except OSError:
        enabled = False
    return json.dumps({'result': {'addon': {'addonid': 'service.fcast.receiver', 'enabled': enabled}}})


xbmc.executeJSONRPC = kodi_jsonrpc


class Receiver(object):
    """A listening socket on the receiver's port, standing in for service.fcast.receiver."""

    def __enter__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(('127.0.0.1', PORT))
        self.sock.listen(4)
        return self

    def __exit__(self, *exc):
        self.sock.close()


class Base(unittest.TestCase):

    def setUp(self):
        kodi.reset()
        for path in (CTL_STATE, CTL_QUEUE, RELOADS, AVAHI_FILE):
            if os.path.exists(path):
                os.remove(path)
        write(CTL_STATE, 'disabled\n')
        if not os.path.isdir(AVAHI):
            os.makedirs(AVAHI)

    def folder(self, **params):
        kodi.directory = None
        plugin.run(3, dict(module='osmcfcast', **params))
        return kodi.directory

    def labels(self):
        return [item.getLabel() for _, item, _ in kodi.directory['items']]


class GroupTests(Base):

    def test_status_off(self):
        state = client.call('fcast', 'status')
        self.assertEqual((state['enabled'], state['published'], state['listening'], state['avahi']),
                         (False, False, False, True))
        self.assertEqual(state['port'], PORT)

    def test_on_publishes_and_off_withdraws(self):
        with Receiver():
            reply = client.call('fcast', 'enable')
            self.assertTrue(reply['enabled'] and reply['published'] and reply['listening'])
            self.assertIn('phones on this network', reply['message'])
        with open(AVAHI_FILE) as published, open(AVAHI_TEMPLATE) as template:
            self.assertEqual(published.read(), template.read())
        self.assertEqual(oct(os.stat(AVAHI_FILE).st_mode & 0o777), '0o644')
        reply = client.call('fcast', 'disable')
        self.assertEqual((reply['enabled'], reply['published']), (False, False))
        self.assertEqual(reply['message'], 'FCast is off.')
        with open(RELOADS) as handle:
            self.assertEqual(handle.read().count('reload avahi-daemon.service'), 2)
        self.assertGreater(client.changed_stamp('fcast'), 0)

    def test_on_but_not_listening_says_so(self):
        reply = client.call('fcast', 'enable')
        self.assertTrue(reply['enabled'])
        self.assertIn('not listening', reply['message'])

    def test_queued_while_kodi_is_not_running(self):
        write(CTL_QUEUE, '')
        reply = client.call('fcast', 'enable')
        self.assertTrue(reply['queued'])
        self.assertIn('when Kodi has started', reply['message'])

    def test_without_osmc_addon_ctl(self):
        ctl = os.environ['OSMC_ADDON_CTL']
        os.chmod(ctl, 0o644)  # not executable: as good as missing
        try:
            for action in ('status', 'enable', 'disable'):
                with self.assertRaises(client.ActionError) as caught:
                    client.call('fcast', action)
                self.assertEqual(caught.exception.code, 'unavailable')
                self.assertIn('apt install osmc-addon-ctl', str(caught.exception))
            self.assertFalse(os.path.exists(AVAHI_FILE))  # nothing half done
        finally:
            os.chmod(ctl, 0o755)

    def test_without_avahi(self):
        shutil.rmtree(os.path.dirname(AVAHI))
        reply = client.call('fcast', 'enable')
        self.assertFalse(reply['published'])
        self.assertFalse(reply['avahi'])
        self.assertTrue(reply['enabled'])


class FolderTests(Base):

    def test_my_osmc_entry(self):
        setting = OSMCSettingClass()
        self.assertEqual(setting.short_name, 'FCast')
        self.assertTrue(setting.focused_icon.endswith('osmcfcast/osmc/FO_Icon.png'))

    def test_off(self):
        self.folder()
        self.assertEqual(self.labels(), ['FCast receiver  [LIGHT]•  Off[/LIGHT]'])
        item = kodi.directory['items'][0][1]
        self.assertIn('Select to turn FCast on', item.plot)
        self.assertFalse(item.selected)

    def test_toggle_on_then_off(self):
        with Receiver():
            self.folder(action='toggle')
            self.assertEqual(kodi.calls('notification')[-1][1],
                             'FCast is on: phones on this network can cast to this device.')
            self.assertIn('Container.Refresh', kodi.builtins)
            self.folder()
            self.assertEqual(self.labels(), ['FCast receiver  [LIGHT]•  On[/LIGHT]', 'Receiver settings…'])
            self.assertTrue(kodi.directory['items'][0][1].selected)
        self.assertTrue(os.path.exists(AVAHI_FILE))
        self.folder(action='toggle')
        self.assertEqual(kodi.calls('notification')[-1][1], 'FCast is off.')
        self.assertFalse(os.path.exists(AVAHI_FILE))

    def test_on_but_not_listening_is_flagged(self):
        client.call('fcast', 'enable')
        self.folder()
        self.assertIn('not listening', self.labels()[0])
        self.assertIn('another program', kodi.directory['items'][0][1].plot)

    def test_receiver_settings(self):
        self.folder(action='settings')
        self.assertEqual(kodi.calls('open_settings'), [('service.fcast.receiver',)])

    def test_device_name(self):
        kodi.settings['service.fcast.receiver']['device_name'] = '  Living room  '
        self.assertEqual(plugin.device_name(), 'Living room')
        kodi.settings['service.fcast.receiver']['device_name'] = ''
        self.assertEqual(plugin.device_name(), socket.gethostname())


class WatcherTests(Base):

    def test_redraws_when_turned_on_elsewhere(self):
        kodi.info_labels['Container.FolderPath'] = 'plugin://service.osmc.settings/?module=osmcfcast'
        watch = watcher.Watcher()
        watch.INTERVAL = 0
        watch.poll()
        watch.poll()
        self.assertEqual(kodi.builtins, [])
        client.call('fcast', 'enable')  # e.g. osmc-action over SSH
        watch.poll()
        self.assertEqual(kodi.builtins, ['Container.Refresh'])


class PackageTests(unittest.TestCase):

    def test_one_version_everywhere(self):
        with open(os.path.join(FILES, 'DEBIAN', 'control')) as handle:
            version = re.search(r'^Version: (\S+)', handle.read(), re.M).group(1)
        with open(os.path.join(APP, 'app.json')) as handle:
            self.assertEqual(json.load(handle)['application'][0]['version'], version)
        for addon in (MODULE_ADDON, RECEIVER_ADDON):
            with open(os.path.join(addon, 'addon.xml')) as handle:
                self.assertIn('version="%s"' % version, handle.read())

    def test_every_string_id_used_exists(self):
        source = ''
        for name in ('plugin.py', 'watcher.py', os.path.join('osmc', 'osmc_setting.py')):
            with open(os.path.join(MODULE_ADDON, 'resources', 'lib', 'osmcfcast', name), encoding='utf-8') as handle:
                source += handle.read()
        used = set(int(n) for n in re.findall(r'\b(320\d\d)\b', source))
        self.assertEqual(sorted(used - set(kodistubs.read_strings(MODULE_ADDON))), [])


if __name__ == '__main__':
    try:
        unittest.main(verbosity=1)
    finally:
        SERVER.shutdown()
        SERVER.server_close()
        shutil.rmtree(TMP, ignore_errors=True)
