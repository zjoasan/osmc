# -*- coding: utf-8 -*-
"""
    Tests for the root helper. They need neither root nor Kodi: all paths are redirected
    to a temp dir and system commands are faked. build.sh runs them before packaging; how
    osmc-actiond and My OSMC use the helper is tested in test_mounts_and_shares.py.

        python3 test/test_helper.py        (or)        python3 -m pytest test/
"""

import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
HELPER = os.path.join(HERE, '..', 'files', 'usr', 'lib', 'mounts-and-shares', 'remotestorage-helper')

# the helper has no .py suffix: load it with an explicit source loader
loader = importlib.machinery.SourceFileLoader('remotestorage_helper', HELPER)
spec = importlib.util.spec_from_loader('remotestorage_helper', loader)
h = importlib.util.module_from_spec(spec)
loader.exec_module(h)

OLD_MARKER = '# Managed by script.module.osmcsetting.remotestorage (My OSMC > Remote Storage)'


class FakeRun(object):
    """Records commands; answers like a healthy system unless told otherwise."""

    def __init__(self):
        self.calls = []
        self.states = {}         # unit -> systemctl is-active answer
        self.start_rc = 0        # rc of 'systemctl start <x>.mount'
        self.journal = ''        # what journalctl prints
        self.smbd_up = False     # pgrep finds smbd
        self.samba_loads_ours = False  # testparm reports the shares in the module's file
        self.smbclient = (0, '') # rc and output of 'smbclient //127.0.0.1/<share>'

    def __call__(self, cmd, timeout=30, stdin=None):
        self.calls.append(cmd)
        if cmd[:2] == ['systemctl', 'is-active']:
            answers = [self.states.get(u, 'active' if u.endswith('.automount') else 'inactive')
                       for u in cmd[2:]]
            return 0, '\n'.join(answers), ''
        if cmd[:2] == ['systemctl', 'start'] and cmd[2].endswith('.mount'):
            if self.start_rc:
                return self.start_rc, '', 'Job for %s failed.' % cmd[2]
            return 0, '', ''
        if cmd[0] == 'journalctl':
            return 0, self.journal, ''
        if cmd[0] == 'testparm':
            ours = ''
            if self.samba_loads_ours and len(cmd) == 3:  # Samba's own configuration, not a test file
                ours = ''.join('[%s]\n' % s['name'] for s in h.load_shares('smb'))
            return 0, '[global]\n[osmc]\n' + ours, ''
        if cmd[0] == 'pgrep':
            return (0 if self.smbd_up else 1), '', ''
        if cmd[0].endswith('smbclient'):
            return self.smbclient[0], '', self.smbclient[1]
        return 0, '', ''

    def ran(self, *prefix):
        return [cmd for cmd in self.calls if cmd[:len(prefix)] == list(prefix)]


class HelperTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(dir=HERE, prefix='.sandbox-')  # /tmp is a forbidden share root
        self.saved_paths = dict(h.PATHS)
        for key, value in self.saved_paths.items():
            h.PATHS[key] = os.path.join(self.tmp, value.lstrip('/'))
        self.saved_roots = h.MOUNT_ROOTS
        self.mnt_root = os.path.join(self.tmp, 'mnt')
        os.makedirs(self.mnt_root)
        h.MOUNT_ROOTS = (self.mnt_root,)
        self.fake = FakeRun()
        self.saved_run = h.run
        h.run = self.fake
        self.share_dir = os.path.join(self.tmp, 'srv', 'media files')
        os.makedirs(self.share_dir)
        os.makedirs(h.PATHS['run_dir'], exist_ok=True)

    def tearDown(self):
        h.PATHS.update(self.saved_paths)
        h.run = self.saved_run
        h.MOUNT_ROOTS = self.saved_roots
        shutil.rmtree(self.tmp)

    def _local(self, name):
        # MOUNT_ROOTS points into the temp dir during tests
        return os.path.join(self.mnt_root, name)

    @staticmethod
    def _read(path):
        with open(path, encoding='utf-8') as handle:
            return handle.read()

    def _store_movies(self, **changes):
        item = {'proto': 'cifs', 'name': 'movies', 'server': 'nas', 'remote': 'Movies',
                'local': self._local('movies'), 'username': 'kodi', 'password': 's3cret'}
        item.update(changes)
        return h.store_mount({'kind': 'mount', 'item': item})

    # -------------------------------------------------- validation

    def test_names(self):
        self.assertEqual(h.v_name('nas-movies_1'), 'nas-movies_1')
        for bad in ('', '-x', 'a b', 'x' * 33, 'a/b', 'a\nb', 'Ä'):
            with self.assertRaises(h.Err):
                h.v_name(bad)

    def test_hosts(self):
        for good in ('192.168.1.10', 'nas', 'nas.local', 'fe80::1'):
            self.assertEqual(h.v_host(good), good)
        for bad in ('nas;rm -rf', '-oops', 'a..b', 'x' * 300):
            with self.assertRaises(h.Err):
                h.v_host(bad)

    def test_mountpoint(self):
        h.MOUNT_ROOTS = self.saved_roots
        self.assertEqual(h.v_mountpoint('/mnt/nas//movies/'), '/mnt/nas/movies')
        for bad in ('/mnt', '/etc/x', '/mnt/../etc', '/mnt/a b', 'mnt/x'):
            with self.assertRaises(h.Err):
                h.v_mountpoint(bad)

    def test_remote_paths(self):
        self.assertEqual(h.v_cifs_remote('/My Movies/HD/'), 'My Movies/HD')
        self.assertEqual(h.v_nfs_remote('/volume1//video'), '/volume1/video')
        for bad in ('a/../b', 'a%b', 'a"b', 'a\\b'):
            with self.assertRaises(h.Err):
                h.v_cifs_remote(bad)

    def test_mount_options_blocklist(self):
        self.assertEqual(h.v_mount_opts(' noserverino, cache=none '), 'noserverino,cache=none')
        for bad in ('credentials=/etc/shadow', 'user=x', 'a;b', 'x y\nz'):
            with self.assertRaises(h.Err):
                h.v_mount_opts(bad)

    def test_password_kept_verbatim(self):
        self.assertEqual(h.v_password('  sp ace,=x  '), '  sp ace,=x  ')
        self.assertIsNone(h.v_password(None))
        with self.assertRaises(h.Err):
            h.v_password('a\nb')

    def test_share_path(self):
        self.assertEqual(h.v_share_path(self.share_dir), self.share_dir)
        for bad in ('/', '/etc', '/root/x', self.share_dir + '/missing'):
            with self.assertRaises(h.Err):
                h.v_share_path(bad)

    def test_nfs_clients_and_options(self):
        self.assertEqual(h.v_nfs_clients('192.168.1.0/24, kodi.local'), '192.168.1.0/24 kodi.local')
        with self.assertRaises(h.Err):
            h.v_nfs_clients('192.168.1.0/99')
        self.assertEqual(h.v_nfs_opts('sync, all_squash,anonuid=1000'), 'sync,all_squash,anonuid=1000')
        for bad in ('rw', 'insecure_locks', 'anonuid=x'):
            with self.assertRaises(h.Err):
                h.v_nfs_opts(bad)

    # -------------------------------------------------- error messages

    def test_cifs_error_names_the_cause(self):
        output = ('mount error(13): Permission denied\n'
                  'Refer to the mount.cifs(8) manual page (e.g. man mount.cifs) and kernel log messages (dmesg)\n')
        text = h.explain_mount_error('cifs', 32, output)
        self.assertTrue(text.startswith('mount error(13): Permission denied - check the username'))
        self.assertNotIn('Refer to', text)
        self.assertEqual(text.count('Permission denied'), 1)

    def test_nfs_and_timeout_errors(self):
        text = h.explain_mount_error('nfs', 32, 'mount.nfs: access denied by server while mounting nas:/v')
        self.assertIn("allow this device's IP address", text)
        self.assertIn('did not answer in time', h.explain_mount_error('nfs', 124, 'timed out after 40 seconds'))
        self.assertEqual(h.explain_mount_error('nfs', 32, 'something odd'), 'something odd')

    def test_failure_reads_the_journal(self):
        self.fake.journal = ('Mounting Mounts and Shares: movies (//nas/Movies)...\n'
                             'mount error(112): Host is down\n'
                             'Refer to the mount.cifs(8) manual page (e.g. man mount.cifs)\n'
                             'mnt-movies.mount: Mount process exited, code=exited, status=32/n/a\n'
                             'Failed to mount Mounts and Shares: movies (//nas/Movies).\n')
        short, full = h.failure({'unit': 'mnt-movies', 'proto': 'cifs'})
        self.assertEqual(short, 'Host is down')
        self.assertTrue(full.startswith('mount error(112): Host is down - the server is off'))

    # -------------------------------------------------- mount units

    def test_systemd_escape(self):
        self.assertEqual(h.systemd_escape_path('/mnt/nas-movies'), 'mnt-nas\\x2dmovies')
        self.assertEqual(h.systemd_escape_path('/media/My.Drive_1'), 'media-My.Drive_1')
        real = shutil.which('systemd-escape')
        if real:
            import subprocess
            for path in ('/mnt/nas-movies', '/media/a.b/c_d', '/mnt/x-y-z'):
                out = subprocess.check_output([real, '--path', path], universal_newlines=True).strip()
                self.assertEqual(h.systemd_escape_path(path), out)

    def test_render_units_cifs(self):
        mount = h.norm_mount({'proto': 'cifs', 'name': 'movies', 'server': 'nas', 'remote': 'Movies',
                              'local': self._local('movies'), 'username': 'kodi', 'vers': '3.0', 'readonly': True})
        unit = h.render_mount_unit(mount, h.mount_options(mount, '/etc/remotestorage/movies.cred'))
        self.assertTrue(unit.startswith(h.MARKER))
        self.assertIn('OnFailure=remotestorage-notify.service', unit)
        self.assertIn('What=//nas/Movies', unit)
        self.assertIn('Where=%s' % self._local('movies'), unit)
        self.assertIn('Type=cifs', unit)
        self.assertIn('credentials=/etc/remotestorage/movies.cred', unit)
        self.assertIn('vers=3.0', unit)
        self.assertIn(',ro,', unit)
        self.assertNotIn('password', unit.lower())
        auto = h.render_automount_unit(mount)
        self.assertIn('[Automount]', auto)
        self.assertIn('WantedBy=multi-user.target', auto)

    def test_render_units_nfs_guest(self):
        mount = h.norm_mount({'proto': 'nfs', 'name': 'tv', 'server': 'fe80::1', 'remote': '/v/tv',
                              'local': self._local('tv')})
        self.assertEqual(h.mount_what(mount), '[fe80::1]:/v/tv')
        opts = h.mount_options(mount, None)
        self.assertTrue(opts.startswith('vers=4,soft'))
        self.assertIn('_netdev', opts)
        guest = h.norm_mount({'proto': 'cifs', 'name': 'g', 'server': 'nas', 'remote': 'pub', 'local': self._local('g')})
        self.assertIn('guest', h.mount_options(guest, None).split(','))

    def test_store_list_edit_delete_mount(self):
        result = self._store_movies()
        self.assertEqual(result['name'], 'movies')
        self.assertEqual(result['warnings'], [])
        creds = h.cred_path('movies')
        self.assertEqual(oct(os.stat(creds).st_mode & 0o777), '0o600')
        self.assertIn('password=s3cret', self._read(creds))

        items = h.list_mounts()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['state'], 'ready')
        self.assertTrue(items[0]['has_password'])
        self.assertNotIn('password', items[0])
        self.assertNotIn('error', items[0])

        # edit: rename + new mount point, password None = keep the stored one
        edit = {'kind': 'mount', 'original': 'movies',
                'item': {'proto': 'cifs', 'name': 'films', 'server': 'nas', 'remote': 'Movies',
                         'local': self._local('films'), 'username': 'kodi', 'password': None}}
        h.store_mount(edit)
        self.assertFalse(os.path.exists(creds))
        self.assertIn('password=s3cret', self._read(h.cred_path('films')))
        self.assertEqual([m['name'] for m in h.managed_mounts()], ['films'])
        self.assertEqual(len([f for f in os.listdir(h.PATHS['unit_dir']) if 'movies' in f]), 0)

        # duplicates are refused
        with self.assertRaises(h.Err):
            self._store_movies(name='films')

        h.delete_mount({'name': 'films'})
        self.assertEqual(h.managed_mounts(), [])
        self.assertFalse(os.path.exists(h.cred_path('films')))

    def test_store_reports_why_mounting_failed(self):
        self.fake.start_rc = 1
        self.fake.journal = 'mount error(112): Host is down\nFailed to mount Mounts and Shares: movies.\n'
        result = self._store_movies()
        self.assertEqual(len(result['warnings']), 1)
        self.assertIn('Host is down', result['warnings'][0])
        self.assertNotIn('Failed to mount', result['warnings'][0])
        # the failure report stays quiet: My OSMC shows this result itself
        self.assertTrue(h.is_quiet(h.systemd_escape_path(self._local('movies'))))

    @mock.patch('shutil.which', lambda name: '/sbin/' + name)  # no cifs-utils needed on the build host
    def test_mount_now(self):
        self._store_movies()
        unit = h.systemd_escape_path(self._local('movies'))
        self.fake.calls = []
        self.assertIn('Mounted at', h.mount_now({'name': 'movies'})['message'])
        self.assertTrue(self.fake.ran('systemctl', 'enable', '--now', unit + '.automount'))
        self.assertTrue(self.fake.ran('systemctl', 'start', unit + '.mount'))

        self.fake.start_rc = 1
        self.fake.journal = 'mount error(13): Permission denied\n'
        with self.assertRaises(h.Err) as caught:
            h.mount_now({'name': 'movies'})
        self.assertIn('Permission denied - check the username', str(caught.exception))
        with self.assertRaises(h.Err):
            h.mount_now({'name': 'nothere'})

    def test_failed_mount_lists_its_error(self):
        self._store_movies()
        unit = h.systemd_escape_path(self._local('movies'))
        self.fake.states[unit + '.mount'] = 'failed'
        self.fake.journal = 'mount error(112): Host is down\n'
        item = h.list_mounts()[0]
        self.assertEqual(item['state'], 'failed')
        self.assertIn('Host is down', item['error'])

    def test_delete_detaches_a_busy_mount(self):
        self._store_movies()
        local = self._local('movies')
        busy = {'count': 2}

        def ismount(path):
            if path == local and busy['count']:
                return True
            return False

        def umount_lazily(cmd, timeout=30, stdin=None):
            self.fake.calls.append(cmd)
            if cmd[:2] == ['umount', '-l']:
                busy['count'] -= 1
            return 0, '', ''

        h.run = umount_lazily
        with mock.patch('os.path.ismount', ismount):
            h.delete_mount({'name': 'movies'})
        self.assertEqual(len(self.fake.ran('umount', '-l', local)), 2)
        self.assertEqual(h.managed_mounts(), [])

    def test_foreign_units_are_ignored(self):
        os.makedirs(h.PATHS['unit_dir'], exist_ok=True)
        with open(os.path.join(h.PATHS['unit_dir'], 'mnt-other.mount'), 'w') as handle:
            handle.write('[Mount]\nWhat=//x/y\nWhere=/mnt/other\n')
        self.assertEqual(h.managed_mounts(), [])

    def test_migrate_updates_units_from_1x(self):
        self._store_movies()
        unit = h.systemd_escape_path(self._local('movies'))
        path = os.path.join(h.PATHS['unit_dir'], unit + '.mount')
        # make it look like 1.0.0 wrote it: old marker, no OnFailure=
        text = self._read(path).replace(h.MARKER, OLD_MARKER)
        text = '\n'.join(l for l in text.splitlines() if not l.startswith('OnFailure=')) + '\n'
        h.atomic_write(path, text)
        self.assertEqual([m['name'] for m in h.managed_mounts()], ['movies'])  # still recognised

        self.fake.calls = []
        result = h.migrate({})
        self.assertIn(unit + '.mount', result['changed'])
        self.assertTrue(self.fake.ran('systemctl', 'daemon-reload'))
        self.assertFalse(self.fake.ran('systemctl', 'stop'))  # mounts in use stay mounted
        updated = self._read(path)
        self.assertTrue(updated.startswith(h.MARKER))
        self.assertIn('OnFailure=remotestorage-notify.service', updated)

        self.fake.calls = []
        self.assertEqual(h.migrate({})['changed'], [])
        self.assertFalse(self.fake.ran('systemctl', 'daemon-reload'))

    @mock.patch('shutil.which', lambda name: '/sbin/' + name)
    def test_a_check_stopped_while_mounting_still_unmounts(self):
        mounted = set()

        def mount_then_stop(cmd, timeout=30, stdin=None):
            self.fake.calls.append(cmd)
            if cmd[0] == 'mount':
                mounted.add(cmd[4])  # mount -t <type> <what> <where> -o <options>
                raise h.Stopped()  # SIGTERM arrives while mount runs; the kernel has mounted it
            if cmd[0] == 'umount':
                mounted.discard(cmd[-1])
            return 0, '', ''

        h.run = mount_then_stop
        payload = {'kind': 'mount', 'item': {'proto': 'cifs', 'name': 'movies', 'server': 'nas', 'remote': 'Movies',
                                             'local': self._local('movies'), 'username': 'kodi', 'password': 'x'}}
        with mock.patch('os.path.ismount', lambda path: path in mounted):
            with self.assertRaises(h.Stopped):
                h.check_mount(payload)
        self.assertEqual(mounted, set())
        self.assertEqual([n for n in os.listdir(h.PATHS['run_dir']) if n.startswith('remotestorage-')], [])

    def test_progress_only_for_osmc_actiond(self):
        saved = sys.stderr
        try:
            sys.stderr = io.StringIO()
            with mock.patch.dict(os.environ, {'OSMC_ACTIOND_JOB': ''}):
                h.progress(50, 'Mounting')
            self.assertEqual(sys.stderr.getvalue(), '')
            with mock.patch.dict(os.environ, {'OSMC_ACTIOND_JOB': 'a1b2c3d4e5f6'}):
                h.progress(50, 'Mounting //nas/Movies')
            self.assertEqual(sys.stderr.getvalue(), '@progress 50 Mounting //nas/Movies\n')
        finally:
            sys.stderr = saved

    def test_owner_is_kodis_user_whoever_runs_the_helper(self):
        entry = mock.Mock(pw_name='osmc', pw_uid=1000, pw_gid=1000)
        with mock.patch.dict(os.environ, {'SUDO_USER': 'someone'}), \
                mock.patch('pwd.getpwnam', lambda name: entry if name == 'osmc' else None):
            self.assertEqual(h.owner(), ('osmc', 1000, 1000))

    # -------------------------------------------------- failure reports

    def test_notify_failures(self):
        self._store_movies()
        unit = h.systemd_escape_path(self._local('movies'))
        os.remove(h.quiet_path(unit))  # the store's own quiet period is over
        self.fake.states[unit + '.mount'] = 'failed'
        self.fake.journal = 'mount error(112): Host is down\n'

        with mock.patch.object(h, 'which', lambda name: '/usr/bin/' + name):
            self.fake.calls = []
            self.assertEqual(h.notify_failures({})['notified'], ['movies'])
            sent = self.fake.ran('/usr/bin/osmc-notify')
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0][-1], 'Could not mount movies: Host is down')
            self.assertIn('--ttl', sent[0])
            self.assertTrue(sent[0][sent[0].index('--id') + 1].startswith('remotestorage-movies-'))

            # quiet while My OSMC reports a mount it started itself
            h.keep_quiet(unit)
            self.assertEqual(h.notify_failures({})['notified'], [])
            os.remove(h.quiet_path(unit))

            # NOTIFY=none in /etc/default/mounts-and-shares
            h.atomic_write(h.PATHS['defaults'], '# comment\nNOTIFY="none"\n')
            self.assertEqual(h.notify_failures({})['notified'], [])

    def test_list_reports_tools(self):
        with mock.patch.object(h, 'which', lambda name: None if name == 'mount.nfs' else '/sbin/' + name):
            tools = h.action_list({'kind': 'mount'})['tools']
        self.assertEqual(tools, {'cifs': True, 'nfs': False, 'smbclient': True, 'showmount': True})

    # -------------------------------------------------- shares

    def test_smb_render_roundtrip(self):
        share = h.norm_share({'proto': 'smb', 'name': 'Media', 'path': self.share_dir,
                              'guest': True, 'comment': 'All media'})
        text = h.render_smb([share])
        self.assertTrue(text.startswith(h.MARKER))
        self.assertIn('[Media]', text)
        self.assertIn('path = %s' % self.share_dir, text)
        self.assertIn('guest ok = yes', text)
        self.assertIn('force user = ', text)
        h.atomic_write(h.PATHS['smb_own_conf'], text)
        loaded = h.load_shares('smb')
        self.assertEqual(loaded[0]['name'], 'Media')
        self.assertEqual(loaded[0]['path'], self.share_dir)

    def test_nfs_render_quotes_spaces(self):
        share = h.norm_share({'proto': 'nfs', 'name': 'media', 'path': self.share_dir,
                              'clients': '192.168.1.0/24 kodi', 'readonly': True})
        text = h.render_nfs([share])
        line = [l for l in text.splitlines() if l.startswith('"')][0]
        self.assertEqual(line, '"%s" 192.168.1.0/24(ro,sync,no_subtree_check) kodi(ro,sync,no_subtree_check)'
                         % self.share_dir)

    def test_share_conflicts(self):
        h.atomic_write(h.PATHS['smb_own_conf'], h.render_smb([h.norm_share(
            {'proto': 'smb', 'name': 'Media', 'path': self.share_dir})]))
        dup = h.norm_share({'proto': 'nfs', 'name': 'media', 'path': self.share_dir, 'clients': '*'})
        with self.assertRaises(h.Err):
            h.merged_shares(dup, None)
        # editing the same share is fine
        merged = h.merged_shares(h.norm_share({'proto': 'smb', 'name': 'Media', 'path': self.share_dir,
                                               'readonly': True}), 'Media')
        self.assertEqual(len(merged['smb']), 1)
        self.assertTrue(merged['smb'][0]['readonly'])
        # names defined elsewhere in samba (testparm reports [osmc]) are refused
        with self.assertRaises(h.Err):
            h.merged_shares(h.norm_share({'proto': 'smb', 'name': 'osmc', 'path': self.share_dir}), None)

    def test_inactive_shares_say_why(self):
        h.atomic_write(h.PATHS['smb_own_conf'], h.render_smb([h.norm_share(
            {'proto': 'smb', 'name': 'Media', 'path': self.share_dir})]))
        h.atomic_write(h.PATHS['nfs_exports'], h.render_nfs([h.norm_share(
            {'proto': 'nfs', 'name': 'films', 'path': self.share_dir, 'clients': '*'})]))
        self.fake.states['nfs-server'] = 'inactive'
        shares = dict((s['name'], s) for s in h.list_shares())
        self.assertEqual(shares['Media']['state'], 'inactive')  # pgrep finds no smbd
        self.assertEqual(shares['Media']['error'], h.SAMBA_NOT_RUNNING)
        self.assertEqual(shares['films']['error'], h.NFS_NOT_RUNNING)

    # -------------------------------------------------- is a stored Samba share served?

    @mock.patch('shutil.which', lambda name: '/usr/bin/' + name)
    def test_smb_share_served_answers(self):
        for answer, expected in (((0, ''), 'served'),
                                 ((1, 'tree connect failed: NT_STATUS_ACCESS_DENIED'), 'served'),
                                 ((1, 'tree connect failed: NT_STATUS_BAD_NETWORK_NAME'), 'missing'),
                                 ((1, 'session setup failed: NT_STATUS_LOGON_FAILURE'), None),
                                 ((1, 'do_connect: Connection to 127.0.0.1 failed '
                                      '(Error NT_STATUS_CONNECTION_REFUSED)'), None)):
            self.fake.smbclient = answer
            self.assertEqual(h.smb_share_served('Media'), expected, answer)
        self.assertEqual(self.fake.ran('/usr/bin/smbclient')[-1],
                         ['/usr/bin/smbclient', '//127.0.0.1/Media', '-N', '-c', 'exit'])
        with mock.patch('shutil.which', lambda name: None):
            self.assertIsNone(h.smb_share_served('Media'))

    def _store_media(self):
        return h.store_share({'kind': 'share', 'item': {'proto': 'smb', 'name': 'Media',
                                                        'path': self.share_dir, 'users': 'osmc'}})

    @mock.patch('shutil.which', lambda name: '/usr/bin/' + name)
    def test_store_samba_share_served(self):
        self.fake.smbd_up = True
        self.fake.samba_loads_ours = True
        self.fake.smbclient = (1, 'tree connect failed: NT_STATUS_ACCESS_DENIED')  # wants a login
        result = self._store_media()
        self.assertEqual(result['warnings'], [])
        self.assertIn('Samba serves it now', result['message'])
        self.assertIn('refresh', result['message'])
        self.assertTrue(self.fake.ran('smbcontrol', 'smbd', 'reload-config'))
        self.assertFalse(self.fake.ran('systemctl', 'restart'))  # never restarted

    @mock.patch('shutil.which', lambda name: '/usr/bin/' + name)
    def test_store_samba_share_missing(self):
        self.fake.smbd_up = True
        self.fake.samba_loads_ours = True
        self.fake.smbclient = (1, 'tree connect failed: NT_STATUS_BAD_NETWORK_NAME')
        result = self._store_media()
        self.assertEqual(result['message'], 'Share "Media" stored.')
        self.assertEqual(len(result['warnings']), 1)
        self.assertIn('does not serve "Media" yet', result['warnings'][0])
        self.assertFalse(self.fake.ran('systemctl', 'restart'))

    @mock.patch('shutil.which', lambda name: '/usr/bin/' + name)
    def test_store_samba_share_not_loaded(self):
        # e.g. an smb-local.conf replaces OSMC's configuration: no point asking smbd
        self.fake.smbd_up = True
        result = self._store_media()
        self.assertIn('smb-local.conf', result['warnings'][0])
        self.assertFalse(self.fake.ran('/usr/bin/smbclient'))

    @mock.patch('shutil.which', lambda name: '/usr/bin/' + name)
    def test_store_samba_share_samba_off(self):
        self.fake.samba_loads_ours = True
        result = self._store_media()
        self.assertEqual(result['warnings'], [h.SAMBA_NOT_RUNNING])
        self.assertFalse(self.fake.ran('/usr/bin/smbclient'))
        self.assertFalse(self.fake.ran('smbcontrol'))

    def test_ensure_include_idempotent(self):
        h.atomic_write(h.PATHS['smb_shares_conf'], '[devices]\n    path = /media\n')
        h.ensure_smb_include()
        h.ensure_smb_include()
        text = self._read(h.PATHS['smb_shares_conf'])
        self.assertEqual(text.count('include = %s' % h.PATHS['smb_own_conf']), 1)
        self.assertTrue(text.startswith('[devices]'))

    # -------------------------------------------------- entry point

    def _main(self, action, stdin='{}'):
        saved_stdin, saved_stdout = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO(stdin), io.StringIO()
        try:
            rc = h.main(['x', action])
            reply = json.loads(sys.stdout.getvalue())
        finally:
            sys.stdin, sys.stdout = saved_stdin, saved_stdout
        return rc, reply

    def test_main_reports_a_stop_as_cancelled_and_cleans_up(self):
        # osmc-actiond stops an action with SIGTERM (timeout, Cancel): the handler unwinds
        def stopped(payload):
            h.stop(15, None)

        with mock.patch('os.geteuid', lambda: 0), mock.patch.dict(h.ACTIONS, {'version': stopped}):
            rc, reply = self._main('version')
        self.assertEqual((rc, reply['ok'], reply['code']), (1, False, 'cancelled'))

    def test_internal_errors_leave_a_trace_on_stderr(self):
        def broken(payload):
            raise KeyError('boom')

        saved = sys.stderr
        sys.stderr = io.StringIO()
        try:
            with mock.patch('os.geteuid', lambda: 0), mock.patch.dict(h.ACTIONS, {'version': broken}):
                rc, reply = self._main('version')
            trace = sys.stderr.getvalue()
        finally:
            sys.stderr = saved
        self.assertIn('Internal error', reply['error'])
        self.assertIn('KeyError', trace)  # osmc-actiond keeps stderr: osmc-action logs

    def test_main_requires_root(self):
        with mock.patch('os.geteuid', lambda: 1000):
            rc, reply = self._main('version')
        self.assertEqual(rc, 1)
        self.assertFalse(reply['ok'])

    def test_main_runs_locked_actions_with_empty_stdin(self):
        # systemd starts notify_failures with stdin from /dev/null; migrate takes the lock
        with mock.patch('os.geteuid', lambda: 0):
            rc, reply = self._main('migrate', stdin='')
            self.assertEqual((rc, reply['ok']), (0, True))
            self.assertTrue(os.path.exists(os.path.join(h.PATHS['state_dir'], 'lock')))
            rc, reply = self._main('notify_failures', stdin='')
            self.assertEqual((rc, reply['ok']), (0, True))
            rc, reply = self._main('nonsense')
            self.assertEqual(rc, 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
