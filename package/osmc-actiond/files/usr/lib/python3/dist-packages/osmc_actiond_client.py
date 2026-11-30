# -*- coding: utf-8 -*-
"""
    Client of osmc-actiond, the shared action backend of the OSMC apps.

    Used by osmc-action (the command line) and by Kodi (osmccommon.osmc_actions), so there
    is one implementation of the protocol. Standard library only.

        import osmc_actiond_client as actiond
        reply = actiond.call('myapp', 'list')                   # waits; raises ActionError
        job = actiond.submit('service', 'start', {'unit': 'myapp.service'})
        job = actiond.wait(job['id'], on_progress=print)         # polls until it ended

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import http.client
import json
import os
import socket
import time
from urllib.parse import quote, urlencode

SOCKET_PATH = os.environ.get('OSMC_ACTIOND_SOCKET', '/run/osmc-actiond.sock')
RUN_DIR = os.environ.get('OSMC_ACTIOND_RUN_DIR', '/run/osmc-actiond')
FINISHED = ('done', 'failed', 'timeout', 'cancelled')


class ActionError(Exception):
    """An action failed, or the backend could not be asked. str() is meant for the user;
    code says what kind (unavailable, not_found, invalid, failed, timeout, cancelled,
    internal, or one the group chose such as "auth"); reply is the whole answer."""

    def __init__(self, message, code='failed', reply=None):
        super(ActionError, self).__init__(message)
        self.code = code
        self.reply = reply or {}


class Unavailable(ActionError):
    """osmc-actiond is not installed, not running, or refuses this user."""

    def __init__(self, message, reply=None):
        super(Unavailable, self).__init__(message, 'unavailable', reply)


class _UnixConnection(http.client.HTTPConnection):

    def __init__(self, path, timeout):
        super(_UnixConnection, self).__init__('osmc-actiond', timeout=timeout)
        self.unix_path = path

    def connect(self):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.unix_path)
        self.sock = sock


def installed():
    return os.path.exists(SOCKET_PATH)


def request(method, path, body=None, timeout=30):
    """(HTTP status, reply dict) of one request; raises Unavailable when nobody answers."""
    data = json.dumps(body).encode('utf-8') if body is not None else None
    connection = _UnixConnection(SOCKET_PATH, timeout)
    try:
        headers = {'Content-Type': 'application/json'} if data is not None else {}
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        status = response.status
    except FileNotFoundError:
        raise Unavailable('The OSMC action backend (osmc-actiond) is not installed. '
                          'Install it with: sudo apt install osmc-actiond')
    except PermissionError:
        raise Unavailable('This user may not use the OSMC action backend '
                          '(it is for root and the osmc group).')
    except ConnectionRefusedError:
        raise Unavailable('The OSMC action backend is not running. '
                          'Start it with: sudo systemctl start osmc-actiond.socket')
    except socket.timeout:
        raise ActionError('The OSMC action backend did not answer within %d seconds.' % timeout,
                          code='timeout')
    except (OSError, http.client.HTTPException) as error:
        raise Unavailable('Could not reach the OSMC action backend: %s' % error)
    finally:
        connection.close()
    try:
        reply = json.loads(raw.decode('utf-8'))
    except ValueError:
        raise ActionError('The OSMC action backend sent an invalid answer (HTTP %d).' % status,
                          code='internal')
    if not isinstance(reply, dict):
        raise ActionError('The OSMC action backend sent an invalid answer.', code='internal')
    return status, reply


def _checked(reply):
    if not reply.get('ok'):
        code = reply.get('code') or 'failed'
        cls = Unavailable if code == 'forbidden' else ActionError
        if cls is Unavailable:
            raise Unavailable(reply.get('error') or 'Refused', reply)
        raise ActionError(reply.get('error') or 'Unknown error', code, reply)
    return reply


def _action_path(group, action, run_async=None):
    path = '/v1/action/%s/%s' % (quote(group, safe=''), quote(action, safe=''))
    if run_async is not None:
        path += '?' + urlencode({'async': '1' if run_async else '0'})
    return path


def call(group, action, payload=None, timeout=None):
    """Runs an action and waits for it. Returns its reply dict (with "ok": True);
    raises ActionError (code, reply) when it failed."""
    status, reply = request('POST', _action_path(group, action, False), payload or {},
                            timeout=(timeout or 120) * 2 + 40)
    if status == 202 and reply.get('ok') and isinstance(reply.get('job'), dict):
        # queued behind other work for longer than the backend waits: follow the job
        job = wait(reply['job']['id'], timeout=timeout)
        return result_of(job)
    return _checked(reply)


def submit(group, action, payload=None):
    """Starts an action as a job and returns the job dict at once."""
    status, reply = request('POST', _action_path(group, action, True), payload or {})
    reply = _checked(reply)
    if isinstance(reply.get('job'), dict):
        return reply['job']
    # the action finished while answering (not possible today, harmless if it ever is)
    return {'id': reply.get('job'), 'state': 'done', 'ok': True, 'result': reply}


def job(job_id):
    return _checked(request('GET', '/v1/jobs/%s' % quote(job_id, safe=''))[1])['job']


def cancel(job_id):
    return _checked(request('POST', '/v1/jobs/%s/cancel' % quote(job_id, safe=''))[1])['job']


def detach(job_id):
    """Nobody watches the job any more: the backend reports its end in Kodi (osmc-notify)."""
    return _checked(request('POST', '/v1/jobs/%s/detach' % quote(job_id, safe=''))[1])['job']


def finished(job_data):
    return job_data.get('state') in FINISHED


def wait(job_id, timeout=None, poll=0.5, on_progress=None):
    """Polls a job until it ended (or timeout seconds passed: then returns it unfinished).
    on_progress(job) is called after every poll; when it returns False, waiting stops."""
    deadline = time.time() + timeout if timeout else None
    while True:
        current = job(job_id)
        if finished(current):
            return current
        if on_progress is not None and on_progress(current) is False:
            return current
        if deadline is not None and time.time() > deadline:
            return current
        time.sleep(poll)


def result_of(job_data):
    """The reply of a finished job, the way call() returns it; raises ActionError if it failed."""
    reply = dict(job_data.get('result') or {})
    if job_data.get('state') == 'done':
        reply.update(ok=True, job=job_data.get('id'))
        return reply
    reply.update(ok=False, job=job_data.get('id'), error=job_data.get('error') or job_data.get('state'),
                 code=job_data.get('code') or job_data.get('state'))
    raise ActionError(reply['error'], reply['code'], reply)


def status():
    return _checked(request('GET', '/v1/status')[1])


def jobs():
    return _checked(request('GET', '/v1/jobs')[1])['jobs']


def logs(lines=100, group=None):
    query = {'lines': str(lines)}
    if group:
        query['group'] = group
    return _checked(request('GET', '/v1/logs?' + urlencode(query))[1])['entries']


def changed_stamp(group):
    """When the group last changed something (0.0 if never): a cheap check for folder
    watchers, no request and no root needed."""
    try:
        return os.stat(os.path.join(RUN_DIR, 'changed', group)).st_mtime
    except OSError:
        return 0.0
