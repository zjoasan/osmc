# -*- coding: utf-8 -*-
"""
    Tests for osmc-actiond, its client library, osmc-action and the built-in groups.
    They need neither root nor systemd: the daemon runs in a thread on a socket in a temp
    folder, with fake helpers, a fake systemctl and a fake osmc-addon-ctl.
    build.sh runs them before packaging.

        python3 tests/test_actiond.py        (or)        python3 -m pytest tests/
"""

import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import stat
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.path.join(HERE, '..', 'files')
DAEMON = os.path.join(FILES, 'usr', 'lib', 'osmc-actiond', 'osmc-actiond')
CLIENT_DIR = os.path.join(FILES, 'usr', 'lib', 'python3', 'dist-packages')
CLI = os.path.join(FILES, 'usr', 'bin', 'osmc-action')
BUILTIN_GROUPS = os.path.join(FILES, 'usr', 'lib', 'osmc-actiond', 'groups')
BUILTIN_DEFS = os.path.join(FILES, 'usr', 'lib', 'osmc-actiond', 'groups.d')

TMP = tempfile.mkdtemp(prefix='actiond-test-')
os.chmod(TMP, 0o755)
SOCK = os.path.join(TMP, 'actiond.sock')
GROUPS = os.path.join(TMP, 'groups.d')
BIN = os.path.join(TMP, 'bin')
LIB = os.path.join(TMP, 'lib')  # copies of the built-in group modules
for folder in (GROUPS, BIN, LIB):
    os.makedirs(folder, mode=0o755)

os.environ.update({
    'OSMC_ACTIOND_SOCKET': SOCK,
    'OSMC_ACTIOND_RUN_DIR': os.path.join(TMP, 'run'),
    'OSMC_ACTIOND_STATE_DIR': os.path.join(TMP, 'state'),
    'OSMC_ACTIOND_GROUP_DIRS': GROUPS,
    'OSMC_ACTIOND_TRUSTED_UID': str(os.getuid()),
    'OSMC_ACTIOND_NOTIFY': os.path.join(BIN, 'osmc-notify'),
    'OSMC_ACTIOND_PATH': BIN + ':/usr/sbin:/usr/bin:/sbin:/bin',
    'OSMC_ACTIOND_SOCKET_MODE': '666',
    'OSMC_ADDON_CTL': os.path.join(BIN, 'osmc-addon-ctl'),
})


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


d = load('osmc_actiond', DAEMON)
d.log = lambda message: None  # keep the test output readable
sys.path.insert(0, CLIENT_DIR)
import osmc_actiond_client as client  # noqa: E402
cli = load('osmc_action_cli', CLI)


def write(path, text, mode=0o644):
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(textwrap.dedent(text).lstrip())
    os.chmod(path, mode)
    return path


# ---- a helper speaking the exec protocol (one JSON object in on stdin, one out on stdout)
HELPER = write(os.path.join(BIN, 'test-helper'), '''
    #!/usr/bin/python3
    import json, os, sys, time
    action = sys.argv[1]
    payload = json.loads(sys.stdin.read() or '{}')
    if action == 'echo':
        print(json.dumps({'ok': True, 'payload': payload, 'uid': os.getuid(),
                          'job_env': os.environ.get('OSMC_ACTIOND_JOB', '')}))
    elif action == 'slow':
        for step in range(4):
            sys.stderr.write('@progress %d step %d\\n' % (step * 25, step)); sys.stderr.flush()
            time.sleep(float(payload.get('step', 0.2)))
        print(json.dumps({'ok': True, 'message': 'Slow thing done.'}))
    elif action == 'fail':
        print(json.dumps({'ok': False, 'error': 'Server unreachable', 'code': 'offline', 'hint': 'check cable'}))
        sys.exit(1)
    elif action == 'garbage':
        sys.stderr.write('Traceback...\\nValueError: broken helper\\n')
        print('not json'); sys.exit(2)
    elif action == 'store':
        print(json.dumps({'ok': True, 'message': 'Stored.'}))
    else:
        print(json.dumps({'ok': False, 'error': 'Unknown action "%s"' % action}))
''', 0o755)

write(os.path.join(GROUPS, 'tester.json'), '''
    {
        "name": "tester",
        "description": "Test helper",
        "exec": "%s",
        "timeout": 20,
        "units": ["tester.service"],
        "notify": {"heading": "Tester"},
        "actions": {
            "*": {},
            "slow": {"async": true, "timeout": 30, "title": "Slow thing"},
            "store": {"lock": true},
            "quick_timeout": {"timeout": 1}
        }
    }
''' % HELPER)

# ---- a module group (in-process), for a backend that keeps state between calls
MODULE = write(os.path.join(LIB, 'mod.py'), '''
    import time
    STATE = {'calls': 0}
    ACTION_OPTIONS = {'sleepy': {'timeout': 1}, 'change': {'lock': True}}

    def hello(payload, ctx):
        STATE['calls'] += 1
        return {'hello': payload.get('name', 'world'), 'calls': STATE['calls'], 'group': ctx.group}

    def auth(payload, ctx):
        raise ActionError('Password needed', code='auth', user='osmc')

    def boom(payload, ctx):
        raise ValueError('kaboom')

    def sleepy(payload, ctx):
        rc, out, err = ctx.run(['sleep', '10'], timeout=30)
        return {'rc': rc}

    def change(payload, ctx):
        ctx.progress(50, 'half way')
        return {'message': 'changed'}

    def state(payload, ctx):
        return {'dir': ctx.state_dir}

    ACTIONS = {'hello': hello, 'auth': auth, 'boom': boom, 'sleepy': sleepy, 'change': change, 'state': state}
''')
write(os.path.join(GROUPS, 'mod.json'), '{"name": "mod", "module": "%s"}' % MODULE)

# ---- the built-in groups, from copies (their files must be trusted, i.e. owned by us here)
for name in ('service', 'addons'):
    shutil.copy(os.path.join(BUILTIN_GROUPS, name + '.py'), os.path.join(LIB, name + '.py'))
    with open(os.path.join(BUILTIN_DEFS, name + '.json'), encoding='utf-8') as handle:
        data = json.load(handle)
    data['module'] = os.path.join(LIB, name + '.py')
    write(os.path.join(GROUPS, name + '.json'), json.dumps(data))

# ---- a group file others may write: must be refused
BAD = write(os.path.join(GROUPS, 'writable.json'), '{"name": "writable", "exec": "%s"}' % HELPER, 0o666)

# ---- fake systemctl / journalctl / osmc-addon-ctl / osmc-notify
SYSTEMD_STATE = os.path.join(TMP, 'systemd-state')
write(os.path.join(BIN, 'systemctl'), '''
    #!/bin/sh
    state=%s
    case "$1" in
        show) [ -f "$state" ] && active=$(cat "$state") || active=inactive
              echo "LoadState=loaded"; echo "ActiveState=$active"; echo "SubState=running"
              echo "UnitFileState=enabled"; echo "Description=Tester Daemon" ;;
        start|restart) [ "$2" = broken.service ] && { echo "Job failed" >&2; exit 1; }
              sleep 0.3; echo active > "$state" ;;
        stop) echo inactive > "$state" ;;
        *) exit 0 ;;
    esac
''' % SYSTEMD_STATE, 0o755)
write(os.path.join(BIN, 'journalctl'), '''
    #!/bin/sh
    echo "tester: line one"; echo "tester: it broke"
''', 0o755)
write(os.path.join(BIN, 'osmc-addon-ctl'), '''
    #!/bin/sh
    case "$1 $2" in
        "status plugin.video.on") echo "plugin.video.on: enabled (version 1.0, online)"; exit 0 ;;
        "status plugin.video.off") echo "plugin.video.off: disabled"; exit 1 ;;
        "enable plugin.video.later") echo "enable plugin.video.later: queued" >&2; exit 4 ;;
        "enable plugin.video.on") echo "plugin.video.on: enabled" >&2; exit 0 ;;
        "list "*) printf 'a.b\\tenabled\\t1.0\\nc.d\\tdisabled\\t2.0\\n'; exit 0 ;;
        *) echo "error: nope" >&2; exit 3 ;;
    esac
''', 0o755)
NOTIFIED = os.path.join(TMP, 'notified')
write(os.path.join(BIN, 'osmc-notify'), '''
    #!/bin/sh
    echo "$@" >> %s
''' % NOTIFIED, 0o755)

SERVER, DAEMON_OBJ = d.build_server(SOCK, idle_exit=0)
threading.Thread(target=SERVER.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()


def wait_for(predicate, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


class DaemonTests(unittest.TestCase):

    def test_status_lists_groups_and_refuses_untrusted_files(self):
        status = client.status()
        names = [group['name'] for group in status['groups']]
        self.assertEqual(sorted(names), ['addons', 'mod', 'service', 'tester'])
        self.assertTrue(any('writable.json' in error for error in status['errors']))
        tester = next(group for group in status['groups'] if group['name'] == 'tester')
        self.assertTrue(tester['actions']['slow']['async'])
        self.assertTrue(tester['actions']['store']['lock'])

    def test_exec_reply_keeps_the_helpers_shape(self):
        reply = client.call('tester', 'echo', {'name': 'x', 'n': [1, 2]})
        self.assertTrue(reply['ok'])
        self.assertEqual(reply['payload'], {'name': 'x', 'n': [1, 2]})
        self.assertEqual(reply['job_env'], reply['job'])

    def test_exec_failure_carries_code_and_extra_fields(self):
        with self.assertRaises(client.ActionError) as caught:
            client.call('tester', 'fail')
        self.assertEqual(str(caught.exception), 'Server unreachable')
        self.assertEqual(caught.exception.code, 'offline')
        self.assertEqual(caught.exception.reply.get('hint'), 'check cable')

    def test_exec_garbage_reports_last_stderr_line(self):
        with self.assertRaises(client.ActionError) as caught:
            client.call('tester', 'garbage')
        self.assertIn('broken helper', str(caught.exception))

    def test_unknown_group_and_action(self):
        for group, action in (('nope', 'x'), ('mod', 'nope')):
            with self.assertRaises(client.ActionError) as caught:
                client.call(group, action)
            self.assertEqual(caught.exception.code, 'not_found')
        status, reply = client.request('POST', '/v1/action/mod/BAD!', {})
        self.assertEqual(status, 404)

    def test_invalid_payload(self):
        status, reply = client.request('POST', '/v1/action/mod/hello', [1, 2])
        self.assertEqual(status, 400)
        self.assertEqual(reply['code'], 'invalid')

    def test_async_job_with_progress(self):
        job = client.submit('tester', 'slow', {'step': 0.15})
        self.assertIn(job['state'], ('queued', 'running'))
        seen = []
        final = client.wait(job['id'], poll=0.05, on_progress=lambda j: seen.append(j.get('progress')))
        self.assertEqual(final['state'], 'done')
        self.assertEqual(final['result']['message'], 'Slow thing done.')
        self.assertTrue(any(p is not None and p >= 25 for p in seen), seen)
        self.assertEqual(final['progress'], 100)
        reply = client.result_of(final)
        self.assertTrue(reply['ok'])

    def test_cancel_kills_the_helper(self):
        job = client.submit('tester', 'slow', {'step': 5})
        self.assertTrue(wait_for(lambda: client.job(job['id'])['state'] == 'running'))
        started = time.time()
        client.cancel(job['id'])
        final = client.wait(job['id'], poll=0.05, timeout=15)
        self.assertEqual(final['state'], 'cancelled')
        self.assertLess(time.time() - started, 8)
        with self.assertRaises(client.ActionError) as caught:
            client.result_of(final)
        self.assertEqual(caught.exception.code, 'cancelled')

    def test_exec_timeout(self):
        write(os.path.join(TMP, 'unused'), '')
        with self.assertRaises(client.ActionError) as caught:
            client.call('tester', 'quick_timeout')  # unknown to the helper, but answers quickly
        self.assertNotEqual(caught.exception.code, 'timeout')
        job = client.submit('mod', 'sleepy')
        final = client.wait(job['id'], poll=0.1, timeout=15)
        self.assertEqual(final['state'], 'timeout')

    def test_module_group(self):
        first = client.call('mod', 'hello', {'name': 'osmc'})
        second = client.call('mod', 'hello')
        self.assertEqual(first['hello'], 'osmc')
        self.assertEqual(second['calls'], first['calls'] + 1)  # the module keeps its state
        with self.assertRaises(client.ActionError) as caught:
            client.call('mod', 'auth')
        self.assertEqual(caught.exception.code, 'auth')
        self.assertEqual(caught.exception.reply.get('user'), 'osmc')
        with self.assertRaises(client.ActionError) as caught:
            client.call('mod', 'boom')
        self.assertEqual(caught.exception.code, 'internal')
        self.assertIn('kaboom', str(caught.exception))

    def test_state_dir_is_private(self):
        path = client.call('mod', 'state')['dir']
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o700)

    def test_changes_are_stamped_for_watchers(self):
        before = client.changed_stamp('mod')
        time.sleep(0.01)
        client.call('mod', 'change')
        self.assertGreater(client.changed_stamp('mod'), before)
        self.assertEqual(client.changed_stamp('nothing-here'), 0.0)

    def test_logs_never_hold_payloads(self):
        client.call('tester', 'echo', {'password': 'hunter2-secret'})
        entries = client.logs(500)
        self.assertTrue(any(e['action'] == 'echo' for e in entries))
        self.assertNotIn('hunter2-secret', json.dumps(entries))
        self.assertTrue(all(e['group'] == 'tester' for e in client.logs(500, 'tester')))

    def test_detached_job_ends_with_a_notification(self):
        if os.path.exists(NOTIFIED):
            os.remove(NOTIFIED)
        job = client.submit('tester', 'slow', {'step': 0.1})
        client.detach(job['id'])
        client.wait(job['id'], poll=0.05)
        self.assertTrue(wait_for(lambda: os.path.exists(NOTIFIED)))
        with open(NOTIFIED) as handle:
            text = handle.read()
        self.assertIn('Slow thing done.', text)
        self.assertIn('--heading Tester', text)

    def test_finished_async_jobs_are_kept_across_restarts(self):
        job = client.submit('tester', 'slow', {'step': 0.01})
        client.wait(job['id'], poll=0.05)
        with open(os.path.join(TMP, 'run', 'jobs.json')) as handle:
            kept = json.load(handle)
        self.assertIn(job['id'], [item['id'] for item in kept])
        again = d.Daemon(DAEMON_OBJ.registry)
        self.assertEqual(again.job(job['id']).state, 'done')

    def test_lock_serialises_one_group(self):
        lock = DAEMON_OBJ.group_lock('tester')
        lock.acquire()
        try:
            job = client.submit('tester', 'store', {})
            time.sleep(0.5)
            self.assertEqual(client.job(job['id'])['state'], 'queued')
        finally:
            lock.release()
        self.assertEqual(client.wait(job['id'], poll=0.05)['state'], 'done')

    @unittest.skipUnless(os.getuid() == 0, 'needs root to try another uid')
    def test_other_users_are_refused(self):
        pid = os.fork()
        if pid == 0:
            code = 1
            try:
                os.setgid(65534)
                os.setuid(65534)
                try:
                    client.status()
                except client.Unavailable as error:
                    code = 0 if 'may use' in str(error) else 2
            finally:
                os._exit(code)
        _, status = os.waitpid(pid, 0)
        self.assertEqual(os.waitstatus_to_exitcode(status), 0)

    def test_a_chmod_is_noticed(self):
        path = os.path.join(GROUPS, 'mod.json')
        self.assertIn('mod', [g['name'] for g in client.status()['groups']])
        os.chmod(path, 0o666)
        try:
            status = client.status()
            self.assertNotIn('mod', [g['name'] for g in status['groups']])
            self.assertTrue(any('mod.json' in error for error in status['errors']))
        finally:
            os.chmod(path, 0o644)
        self.assertIn('mod', [g['name'] for g in client.status()['groups']])

    def test_check_mode(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(d.check_files([os.path.join(GROUPS, 'mod.json')]), 0)
            self.assertEqual(d.check_files([os.path.join(GROUPS, 'writable.json')]), 0)  # contents are fine
            bad = write(os.path.join(TMP, 'bad.json'), '{"name": "Bad Name", "exec": "/bin/true"}')
            self.assertEqual(d.check_files([bad]), 1)


class GroupValidationTests(unittest.TestCase):

    def group(self, data):
        path = write(os.path.join(TMP, 'g.json'), json.dumps(data))
        return d.Group(data, path)

    def test_rejections(self):
        cases = [
            {'name': 'x'},                                               # neither exec nor module
            {'name': 'x', 'exec': HELPER, 'module': MODULE},             # both
            {'name': 'x', 'exec': 'relative/path'},
            {'name': 'x', 'exec': HELPER, 'timeout': 0},
            {'name': 'x', 'exec': HELPER, 'units': ['rm -rf /']},
            {'name': 'x', 'exec': HELPER, 'actions': {'Bad': {}}},
            {'name': 'x', 'exec': HELPER, 'actions': {'a': {'speed': 1}}},
            {'name': 'x', 'exec': HELPER, 'extra': 1},
            {'name': 'x', 'module': MODULE, 'user': 'osmc'},
        ]
        for data in cases:
            with self.assertRaises(ValueError, msg=data):
                self.group(data)

    def test_exec_wildcard_and_defaults(self):
        group = self.group({'name': 'x', 'exec': HELPER, 'actions': {'*': {'timeout': 7}}})
        self.assertEqual(group.spec('anything').timeout, 7)
        self.assertIsNone(group.spec('Bad-Name'))
        group = self.group({'name': 'x', 'exec': HELPER, 'actions': {'only': {}}})
        self.assertIsNone(group.spec('other'))

    def test_untrusted_helper_is_refused(self):
        loose = write(os.path.join(BIN, 'loose-helper'), '#!/bin/sh\n', 0o777)
        with self.assertRaises(ValueError):
            self.group({'name': 'x', 'exec': loose})


class BuiltinGroupTests(unittest.TestCase):

    def test_service_only_controls_listed_units(self):
        with self.assertRaises(client.ActionError) as caught:
            client.call('service', 'status', {'unit': 'ssh.service'})
        self.assertEqual(caught.exception.code, 'invalid')

    def test_service_start_stop(self):
        before = client.changed_stamp('tester')
        job = client.submit('service', 'start', {'unit': 'tester.service'})
        final = client.wait(job['id'], poll=0.05)
        self.assertEqual(final['state'], 'done', final)
        self.assertTrue(final['result']['active'])
        self.assertEqual(final['result']['message'], 'Tester Daemon started.')
        self.assertGreater(client.changed_stamp('tester'), before)  # the owning group redraws
        self.assertTrue(client.call('service', 'status', {'unit': 'tester.service'})['active'])
        final = client.wait(client.submit('service', 'stop', {'unit': 'tester.service'})['id'], poll=0.05)
        self.assertFalse(final['result']['active'])

    def test_addons_maps_osmc_addon_ctl(self):
        self.assertTrue(client.call('addons', 'status', {'id': 'plugin.video.on'})['enabled'])
        self.assertFalse(client.call('addons', 'status', {'id': 'plugin.video.off'})['enabled'])
        self.assertTrue(client.call('addons', 'enable', {'id': 'plugin.video.later'})['queued'])
        self.assertFalse(client.call('addons', 'enable', {'id': 'plugin.video.on'})['queued'])
        items = client.call('addons', 'list')['items']
        self.assertEqual(items[1], {'id': 'c.d', 'enabled': False, 'version': '2.0'})
        with self.assertRaises(client.ActionError) as caught:
            client.call('addons', 'disable', {'id': 'x.y'})
        self.assertIn('nope', str(caught.exception))
        with self.assertRaises(client.ActionError) as caught:
            client.call('addons', 'enable', {'id': '../etc'})
        self.assertEqual(caught.exception.code, 'invalid')


class CliTests(unittest.TestCase):

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_payload_forms(self):
        self.assertEqual(cli.parse_payload(['{"a": 1}']), {'a': 1})
        self.assertEqual(cli.parse_payload(['unit=x.service', 'ids=[1,2]', 'on=true']),
                         {'unit': 'x.service', 'ids': [1, 2], 'on': True})
        with self.assertRaises(ValueError):
            cli.parse_payload(['novalue'])

    def test_call_and_exit_codes(self):
        code, out, err = self.run_cli('call', 'tester', 'echo', 'a=1')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['payload'], {'a': 1})
        code, out, err = self.run_cli('call', 'tester', 'fail')
        self.assertEqual(code, 1)
        self.assertIn('Server unreachable', err)
        code, out, err = self.run_cli('call', '--async', '--wait', 'tester', 'slow', 'step=0.01')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['state'], 'done')

    def test_unavailable(self):
        saved = client.SOCKET_PATH
        client.SOCKET_PATH = os.path.join(TMP, 'missing.sock')
        try:
            code, out, err = self.run_cli('status')
        finally:
            client.SOCKET_PATH = saved
        self.assertEqual(code, 3)
        self.assertIn('not installed', err)


if __name__ == '__main__':
    try:
        unittest.main(verbosity=1)
    finally:
        SERVER.shutdown()
        SERVER.server_close()
        shutil.rmtree(TMP, ignore_errors=True)
