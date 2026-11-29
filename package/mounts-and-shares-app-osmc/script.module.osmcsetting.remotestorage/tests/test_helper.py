# -*- coding: utf-8 -*-
"""
    Tests for the privileged helper. They need neither root nor Kodi:
    all paths are redirected to a temp dir and system commands are faked.

        python3 -m pytest tests/        (or)        python3 tests/test_helper.py
"""

import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
HELPER = os.path.join(HERE, '..', 'resources', 'bin', 'remotestorage_helper.py')

spec = importlib.util.spec_from_file_location('remotestorage_helper', HELPER)
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)


class FakeRun(object):
    """Records commands; answers like a healthy system."""

    def __init__(self):
        self.calls = []

    def __call__(self, cmd, timeout=30, stdin=None):
        self.calls.append(cmd)
        if cmd[:2] == ['systemctl', 'is-active']:
            return 0, '\n'.join('active' if u.endswith('.automount') else 'inactive' for u in cmd[2:]), ''
        if cmd[0] == 'testparm':
            return 0, '[global]\n[osmc]\n', ''
        if cmd[0] == 'pgrep':
            return 1, '', ''
        return 0, '', ''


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

    # -------------------------------------------------- mounts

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
        payload = {'kind': 'mount', 'item': {'proto': 'cifs', 'name': 'movies', 'server': 'nas',
                                             'remote': 'Movies', 'local': self._local('movies'),
                                             'username': 'kodi', 'password': 's3cret'}}
        result = h.store_mount(payload)
        self.assertEqual(result['name'], 'movies')
        creds = h.cred_path('movies')
        self.assertEqual(oct(os.stat(creds).st_mode & 0o777), '0o600')
        self.assertIn('password=s3cret', open(creds).read())

        items = h.managed_mounts(with_state=True)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['state'], 'ready')
        self.assertTrue(items[0]['has_password'])
        self.assertNotIn('password', items[0])

        # edit: rename + new mount point, password None = keep the stored one
        edit = {'kind': 'mount', 'original': 'movies',
                'item': dict(payload['item'], name='films', local=self._local('films'), password=None)}
        h.store_mount(edit)
        self.assertFalse(os.path.exists(creds))
        self.assertIn('password=s3cret', open(h.cred_path('films')).read())
        names = [m['name'] for m in h.managed_mounts()]
        self.assertEqual(names, ['films'])
        self.assertEqual(len([f for f in os.listdir(h.PATHS['unit_dir']) if 'movies' in f]), 0)

        # duplicates are refused
        with self.assertRaises(h.Err):
            h.store_mount({'kind': 'mount', 'item': dict(payload['item'], name='films', password='x')})

        h.delete_mount({'name': 'films'})
        self.assertEqual(h.managed_mounts(), [])
        self.assertFalse(os.path.exists(h.cred_path('films')))

    def test_foreign_units_are_ignored(self):
        os.makedirs(h.PATHS['unit_dir'], exist_ok=True)
        with open(os.path.join(h.PATHS['unit_dir'], 'mnt-other.mount'), 'w') as handle:
            handle.write('[Mount]\nWhat=//x/y\nWhere=/mnt/other\n')
        self.assertEqual(h.managed_mounts(), [])

    def _local(self, name):
        # MOUNT_ROOTS points into the temp dir during tests
        return os.path.join(self.mnt_root, name)

    # -------------------------------------------------- shares

    def test_smb_render_roundtrip(self):
        share = h.norm_share({'proto': 'smb', 'name': 'Media', 'path': self.share_dir,
                              'guest': True, 'comment': 'All media'})
        text = h.render_smb([share])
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

    def test_ensure_include_idempotent(self):
        h.atomic_write(h.PATHS['smb_shares_conf'], '[devices]\n    path = /media\n')
        h.ensure_smb_include()
        h.ensure_smb_include()
        text = open(h.PATHS['smb_shares_conf']).read()
        self.assertEqual(text.count('include = %s' % h.PATHS['smb_own_conf']), 1)
        self.assertTrue(text.startswith('[devices]'))

    # -------------------------------------------------- entry point

    def test_main_requires_root(self):
        if os.geteuid() == 0:
            self.skipTest('running as root')
        import io
        saved_stdin, saved_stdout = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO('{}'), io.StringIO()
        try:
            rc = h.main(['x', 'version'])
            reply = json.loads(sys.stdout.getvalue())
        finally:
            sys.stdin, sys.stdout = saved_stdin, saved_stdout
        self.assertEqual(rc, 1)
        self.assertFalse(reply['ok'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
