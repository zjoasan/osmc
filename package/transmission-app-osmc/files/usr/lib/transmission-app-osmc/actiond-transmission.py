# -*- coding: utf-8 -*-
"""
    osmc-actiond group "transmission" (transmission-app-osmc): Transmission's JSON-RPC
    for My OSMC > Transmission, installed as /usr/lib/transmission-app-osmc/actiond-transmission.py
    and declared in /usr/lib/osmc-actiond/groups.d/transmission.json.

    It runs inside osmc-actiond, so the RPC session outlives a single call:
      - the X-Transmission-Session-Id handshake (HTTP 409, then the same request again
        with the id) is done here, once per daemon start, not per request or per widget;
      - where the RPC listens, and whether it wants a password, is read from the daemon's
        own settings.json (found through transmission.service: its User= and any -g);
      - the password in settings.json is only a salted hash, so a password is needed when
        authentication is on: the one stored with set_credentials, else osmc/osmc (what the
        App Store entry promises), else the reply says "auth" and My OSMC asks for it.

    Files are never touched here: adding uses the daemon's own download folder and
    "remove and delete files" asks the daemon to delete them, so everything on disk is done
    by Transmission as its user (osmc) with that user's permissions. Whether that user can
    write to the download folder is checked and reported.

    Actions:
        list                          state (running, stopped, starting, auth, forbidden),
                                      session (speeds, limits, download folder, free space)
                                      and the torrents
        start / stop     {"ids": [..]} or {"all": true}
        add              {"url": magnet or http(s) .torrent} or {"metainfo": base64}
        remove           {"ids": [..], "delete_data": bool}
        set_speed        {"down_limited", "down_limit", "up_limited", "up_limit",
                          "alt_down", "alt_up"} (kB/s, any subset)
        alt_speed        {"enabled": bool}
        set_credentials  {"username", "password"}  (tested before it is kept)
        forget_credentials

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import base64
import http.client
import json
import os
import pwd
import re
import shlex
import socket
import threading

UNIT = 'transmission.service'
DEFAULT_USER = 'osmc'
DEFAULT_PASSWORD = 'osmc'
SETTINGS_OVERRIDE = os.environ.get('TRANSMISSION_SETTINGS')  # tests
RPC_TIMEOUT = 15
MAX_SETTINGS = 1 << 20
MAX_IDS = 2000
MAX_METAINFO = 16 << 20

RE_HASH = re.compile(r'^[0-9a-fA-F]{40}$')
RE_MAGNET = re.compile(r'^magnet:\?\S*xt=urn:bt[im]h:[0-9A-Za-z]{32,68}', re.I)
RE_WEB = re.compile(r'^https?://[^\s/$.?#][^\s]*$', re.I)
RE_PATH = re.compile(r'^/[A-Za-z0-9._~/-]*$')

ACTION_OPTIONS = {
    'list': {'timeout': 30},
    'start': {'timeout': 30, 'changes': True, 'title': 'Start torrents'},
    'stop': {'timeout': 30, 'changes': True, 'title': 'Stop torrents'},
    'add': {'timeout': 90, 'changes': True, 'title': 'Add torrent'},
    'remove': {'timeout': 60, 'changes': True, 'title': 'Remove torrent'},
    'set_speed': {'timeout': 30, 'changes': True, 'title': 'Speed limits'},
    'alt_speed': {'timeout': 30, 'changes': True, 'title': 'Alternative speeds'},
    'set_credentials': {'timeout': 30, 'changes': True, 'title': 'Password'},
    'forget_credentials': {'timeout': 10, 'changes': True},
}

# torrent-get fields (Transmission 2.80 and later, RPC 15+; 4.x still takes these names)
TORRENT_FIELDS = ['id', 'hashString', 'name', 'status', 'error', 'errorString', 'percentDone',
                  'metadataPercentComplete', 'recheckProgress', 'rateDownload', 'rateUpload', 'eta',
                  'uploadRatio', 'sizeWhenDone', 'leftUntilDone', 'uploadedEver', 'isFinished',
                  'peersConnected', 'peersSendingToUs', 'peersGettingFromUs', 'downloadDir',
                  'addedDate', 'queuePosition']
SESSION_FIELDS = ['version', 'rpc-version', 'download-dir', 'speed-limit-down', 'speed-limit-down-enabled',
                  'speed-limit-up', 'speed-limit-up-enabled', 'alt-speed-enabled', 'alt-speed-down',
                  'alt-speed-up', 'units']

_sessions = {}   # (host, port, path) -> X-Transmission-Session-Id
_lock = threading.Lock()

try:
    ActionError  # osmc-actiond puts it into the module before loading it
except NameError:  # loaded on its own (tests, a quick look in a shell)
    class ActionError(Exception):
        def __init__(self, message, code='failed', **extra):
            super(ActionError, self).__init__(message)
            self.code = code
            self.extra = extra


# --------------------------------------------------------------------------- where Transmission is

def unit_info(ctx):
    """User=, the config dir from ExecStart's -g/--config-dir, and ActiveState of the unit."""
    rc, out, err = ctx.run(['systemctl', 'show', '--no-pager', '-p', 'User', '-p', 'ExecStart',
                            '-p', 'ActiveState', '-p', 'LoadState', UNIT], timeout=15)
    values = {}
    for line in out.splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            values[key] = value
    config_dir = None
    match = re.search(r'argv\[\]=([^;]*)', values.get('ExecStart', ''))
    if match:
        try:
            argv = shlex.split(match.group(1))
        except ValueError:
            argv = match.group(1).split()
        for index, arg in enumerate(argv):
            if arg in ('-g', '--config-dir') and index + 1 < len(argv):
                config_dir = argv[index + 1]
            elif arg.startswith('--config-dir='):
                config_dir = arg.split('=', 1)[1]
    return {'user': values.get('User') or DEFAULT_USER, 'config_dir': config_dir,
            'state': values.get('ActiveState', ''), 'loaded': values.get('LoadState') == 'loaded'}


def read_json_limited(path):
    """settings.json, read as root from the daemon user's home: no symlinks, a size limit."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as handle:
        data = handle.read(MAX_SETTINGS + 1)
    if len(data) > MAX_SETTINGS:
        raise ValueError('too large')
    return json.loads(data.decode('utf-8'))


def config(ctx):
    unit = unit_info(ctx)
    try:
        entry = pwd.getpwnam(unit['user'])
        home, uid, gid = entry.pw_dir, entry.pw_uid, entry.pw_gid
    except KeyError:
        home, uid, gid = '/home/%s' % unit['user'], None, None
    path = SETTINGS_OVERRIDE or os.path.join(unit['config_dir'] or os.path.join(home, '.config',
                                                                                 'transmission-daemon'),
                                             'settings.json')
    try:
        settings = read_json_limited(path)
        if not isinstance(settings, dict):
            settings = {}
    except (OSError, ValueError):
        settings = {}  # not written yet (never started): Transmission's defaults
    bind = str(settings.get('rpc-bind-address', '0.0.0.0') or '0.0.0.0')
    host = {'0.0.0.0': '127.0.0.1', '::': '::1', '': '127.0.0.1'}.get(bind, bind)
    rpc_url = str(settings.get('rpc-url', '/transmission/') or '/transmission/')
    if not RE_PATH.match(rpc_url):
        rpc_url = '/transmission/'
    try:
        port = int(settings.get('rpc-port', 9091))
    except (TypeError, ValueError):
        port = 9091
    return {'unit': unit, 'uid': uid, 'gid': gid, 'user': unit['user'], 'settings_path': path,
            'host': host, 'port': port if 0 < port < 65536 else 9091,
            'path': rpc_url.rstrip('/') + '/rpc',
            'auth': bool(settings.get('rpc-authentication-required', False)),
            'username': str(settings.get('rpc-username', '') or ''),
            'download_dir': settings.get('download-dir')}


# --------------------------------------------------------------------------- credentials

def credentials_path(ctx):
    return os.path.join(ctx.state_dir, 'credentials.json')


def stored_credentials(ctx):
    try:
        with open(credentials_path(ctx), 'r', encoding='utf-8') as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get('password'), str):
            return str(data.get('username') or ''), data['password']
    except (OSError, ValueError):
        pass
    return None


def credentials_for(ctx, conf):
    if not conf['auth']:
        return None
    return stored_credentials(ctx) or (conf['username'] or DEFAULT_USER, DEFAULT_PASSWORD)


# --------------------------------------------------------------------------- the RPC

def rpc(conf, method, arguments=None, creds=None):
    """The arguments of a successful reply; ActionError (not_running, auth, forbidden, rpc)."""
    key = (conf['host'], conf['port'], conf['path'])
    body = json.dumps({'method': method, 'arguments': arguments or {}}).encode('utf-8')
    for _ in range(3):
        headers = {'Content-Type': 'application/json'}
        with _lock:
            if _sessions.get(key):
                headers['X-Transmission-Session-Id'] = _sessions[key]
        if creds:
            token = base64.b64encode(('%s:%s' % creds).encode('utf-8')).decode('ascii')
            headers['Authorization'] = 'Basic ' + token
        connection = http.client.HTTPConnection(conf['host'], conf['port'], timeout=RPC_TIMEOUT)
        try:
            connection.request('POST', conf['path'], body=body, headers=headers)
            response = connection.getresponse()
            data = response.read()
            status = response.status
            session_id = response.getheader('X-Transmission-Session-Id')
        except ConnectionRefusedError:
            raise ActionError('Transmission is not answering yet (port %d).' % conf['port'], code='not_running')
        except socket.timeout:
            raise ActionError('Transmission did not answer within %d seconds.' % RPC_TIMEOUT, code='timeout')
        except (OSError, http.client.HTTPException) as error:
            raise ActionError('Could not reach Transmission: %s' % error, code='not_running')
        finally:
            connection.close()

        if status == 409 and session_id:
            # Transmission's CSRF guard: take the session id it hands out and ask again
            with _lock:
                _sessions[key] = session_id
            continue
        if status == 401:
            raise ActionError('Transmission asks for a user name and password.', code='auth')
        if status == 403:
            raise ActionError("Transmission refuses this device: add 127.0.0.1 to rpc-whitelist in %s "
                              "(with Transmission stopped)." % conf['settings_path'], code='forbidden')
        if status != 200:
            raise ActionError('Transmission answered with HTTP %d.' % status, code='rpc')
        try:
            reply = json.loads(data.decode('utf-8'))
        except ValueError:
            raise ActionError('Transmission sent an answer that is not JSON.', code='rpc')
        if reply.get('result') != 'success':
            raise ActionError('Transmission: %s' % reply.get('result'), code='rpc')
        return reply.get('arguments') or {}
    raise ActionError('Transmission keeps refusing its own session id.', code='rpc')


def call(ctx, method, arguments=None, conf=None):
    conf = conf or config(ctx)
    return rpc(conf, method, arguments, credentials_for(ctx, conf))


# --------------------------------------------------------------------------- what is shown

def writable_by(path, uid, gid):
    """Whether uid (with gid and its groups) may create files in path."""
    try:
        info = os.stat(path)
    except OSError:
        return False
    if uid is None or uid == 0:
        return True
    if info.st_uid == uid:
        return bool(info.st_mode & 0o200)
    try:
        groups = os.getgrouplist(pwd.getpwuid(uid).pw_name, gid)
    except KeyError:
        groups = [gid]
    if info.st_gid in groups:
        return bool(info.st_mode & 0o020)
    return bool(info.st_mode & 0o002)


def state_of(torrent):
    if torrent.get('error'):
        return 'error'
    status = torrent.get('status')
    if status == 0:
        return 'finished' if torrent.get('isFinished') else 'paused'
    if status in (1, 3, 5):
        return 'queued'
    if status == 2:
        return 'checking'
    if status == 4:
        return 'metadata' if torrent.get('metadataPercentComplete', 1) < 1 else 'downloading'
    if status == 6:
        return 'seeding'
    return 'unknown'


def torrent_view(torrent):
    eta = torrent.get('eta', -1)
    ratio = torrent.get('uploadRatio', -1)
    size = torrent.get('sizeWhenDone') or 0
    state = state_of(torrent)
    percent = torrent.get('recheckProgress', 0) if state == 'checking' else torrent.get('percentDone', 0)
    return {
        'id': torrent.get('id'), 'hash': torrent.get('hashString', ''), 'name': torrent.get('name', ''),
        'state': state, 'percent': round(100.0 * (percent or 0), 1),
        'down': torrent.get('rateDownload', 0), 'up': torrent.get('rateUpload', 0),
        'eta': eta if isinstance(eta, int) and eta >= 0 else None,
        'ratio': 'inf' if ratio == -2 else (round(ratio, 2) if isinstance(ratio, (int, float)) and ratio >= 0 else None),
        'size': size, 'done': size - (torrent.get('leftUntilDone') or 0),
        'uploaded': torrent.get('uploadedEver', 0),
        'error': torrent.get('errorString', '') if torrent.get('error') else '',
        'peers': torrent.get('peersConnected', 0), 'sending': torrent.get('peersSendingToUs', 0),
        'receiving': torrent.get('peersGettingFromUs', 0), 'dir': torrent.get('downloadDir', ''),
        'added': torrent.get('addedDate', 0), 'queue': torrent.get('queuePosition', 0),
    }


def session_view(conf, session, stats, free):
    download_dir = session.get('download-dir') or conf.get('download_dir') or ''
    problem = ''
    if download_dir and not os.path.isdir(download_dir):
        problem = 'The download folder %s does not exist.' % download_dir
    elif download_dir and not writable_by(download_dir, conf['uid'], conf['gid']):
        problem = 'Transmission runs as %s, who cannot write to %s.' % (conf['user'], download_dir)
    units = session.get('units') or {}
    return {
        'version': session.get('version', ''), 'rpc_version': session.get('rpc-version'),
        'download_dir': download_dir, 'free_space': free, 'download_dir_problem': problem,
        'user': conf['user'], 'speed_bytes': units.get('speed-bytes', 1000),
        'down_speed': stats.get('downloadSpeed', 0), 'up_speed': stats.get('uploadSpeed', 0),
        'count': stats.get('torrentCount', 0), 'active': stats.get('activeTorrentCount', 0),
        'paused': stats.get('pausedTorrentCount', 0),
        'down_limited': bool(session.get('speed-limit-down-enabled')), 'down_limit': session.get('speed-limit-down', 0),
        'up_limited': bool(session.get('speed-limit-up-enabled')), 'up_limit': session.get('speed-limit-up', 0),
        'alt_enabled': bool(session.get('alt-speed-enabled')), 'alt_down': session.get('alt-speed-down', 0),
        'alt_up': session.get('alt-speed-up', 0),
    }


# --------------------------------------------------------------------------- actions

def list_torrents(payload, ctx):
    conf = config(ctx)
    base = {'unit': UNIT, 'torrents': [], 'session': None, 'auth': conf['auth']}
    unit_state = conf['unit']['state']
    if not conf['unit']['loaded']:
        return dict(base, state='missing', message='transmission.service is not installed.')
    if unit_state == 'activating':
        return dict(base, state='starting')
    if unit_state != 'active':
        return dict(base, state='stopped', unit_state=unit_state)
    creds = credentials_for(ctx, conf)
    try:
        session = rpc(conf, 'session-get', {'fields': SESSION_FIELDS}, creds)
        stats = rpc(conf, 'session-stats', {}, creds)
        torrents = rpc(conf, 'torrent-get', {'fields': TORRENT_FIELDS}, creds).get('torrents', [])
    except ActionError as error:
        if error.code == 'not_running':
            return dict(base, state='starting')  # the unit is up, the RPC not yet (its start delay)
        if error.code in ('auth', 'forbidden'):
            return dict(base, state=error.code, message=str(error),
                        username=(stored_credentials(ctx) or (conf['username'] or DEFAULT_USER, ''))[0])
        raise
    free = None
    if session.get('download-dir'):
        try:
            free = rpc(conf, 'free-space', {'path': session['download-dir']}, creds).get('size-bytes')
        except ActionError:
            free = None
    return dict(base, state='running', session=session_view(conf, session, stats, free),
                torrents=[torrent_view(t) for t in torrents])


def ids_of(payload, allow_all=True):
    if allow_all and payload.get('all') is True:
        return None
    ids = payload.get('ids')
    if not isinstance(ids, list) or not ids or len(ids) > MAX_IDS:
        raise ActionError('Say which torrents: "ids" (a list) or "all": true', code='invalid')
    for value in ids:
        if isinstance(value, bool) or not ((isinstance(value, int) and value > 0) or
                                           (isinstance(value, str) and RE_HASH.match(value))):
            raise ActionError('Invalid torrent id: %r' % (value,), code='invalid')
    return ids


def counted(ids, one, many, every):
    if ids is None:
        return every
    return one if len(ids) == 1 else many % len(ids)


def start(payload, ctx):
    ids = ids_of(payload)
    call(ctx, 'torrent-start', {} if ids is None else {'ids': ids})
    return {'message': counted(ids, 'Torrent resumed.', '%d torrents resumed.', 'All torrents started.')}


def stop(payload, ctx):
    ids = ids_of(payload)
    call(ctx, 'torrent-stop', {} if ids is None else {'ids': ids})
    return {'message': counted(ids, 'Torrent paused.', '%d torrents paused.', 'All torrents stopped.')}


def add(payload, ctx):
    arguments = {'paused': bool(payload.get('paused'))}
    url = payload.get('url')
    metainfo = payload.get('metainfo')
    if isinstance(url, str) and url.strip():
        url = url.strip()
        if len(url) > 8192 or any(ord(char) < 32 for char in url) or \
                not (RE_MAGNET.match(url) or RE_WEB.match(url)):
            raise ActionError('That is not a magnet link or a web address of a .torrent file.', code='invalid')
        arguments['filename'] = url
    elif isinstance(metainfo, str) and metainfo:
        if len(metainfo) > MAX_METAINFO:
            raise ActionError('That .torrent file is too large.', code='invalid')
        try:
            base64.b64decode(metainfo, validate=True)
        except (ValueError, TypeError):
            raise ActionError('The .torrent file is not valid base64.', code='invalid')
        arguments['metainfo'] = metainfo
    else:
        raise ActionError('Give a "url" (magnet link or .torrent web address) or "metainfo".', code='invalid')
    # no download-dir: Transmission saves where it always does, as its own user
    reply = call(ctx, 'torrent-add', arguments)
    added = reply.get('torrent-added')
    duplicate = reply.get('torrent-duplicate')
    torrent = added or duplicate or {}
    name = torrent.get('name') or 'The torrent'
    return {'id': torrent.get('id'), 'hash': torrent.get('hashString', ''), 'name': name,
            'duplicate': bool(duplicate and not added),
            'message': ('%s is already in Transmission.' % name) if duplicate and not added
            else ('%s added.' % name)}


def remove(payload, ctx):
    ids = ids_of(payload, allow_all=False)
    delete = bool(payload.get('delete_data'))
    conf = config(ctx)
    names = []
    if len(ids) == 1:
        found = rpc(conf, 'torrent-get', {'ids': ids, 'fields': ['name']},
                    credentials_for(ctx, conf)).get('torrents', [])
        names = [t.get('name') for t in found if t.get('name')]
    # Transmission deletes the files itself, as its user: never root
    rpc(conf, 'torrent-remove', {'ids': ids, 'delete-local-data': delete}, credentials_for(ctx, conf))
    what = '"%s"' % names[0] if names else ('%d torrents' % len(ids) if len(ids) > 1 else 'The torrent')
    return {'message': '%s removed%s.' % (what, ' and its files deleted' if delete else '')}


SPEED_KEYS = {'down_limited': ('speed-limit-down-enabled', bool), 'down_limit': ('speed-limit-down', int),
              'up_limited': ('speed-limit-up-enabled', bool), 'up_limit': ('speed-limit-up', int),
              'alt_down': ('alt-speed-down', int), 'alt_up': ('alt-speed-up', int)}


def set_speed(payload, ctx):
    arguments = {}
    for key, (rpc_key, kind) in SPEED_KEYS.items():
        if key not in payload:
            continue
        value = payload[key]
        if kind is bool:
            if not isinstance(value, bool):
                raise ActionError('%s must be true or false' % key, code='invalid')
        elif isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10000000:
            raise ActionError('%s must be 1 to 10000000 kB/s' % key, code='invalid')
        arguments[rpc_key] = value
    if not arguments:
        raise ActionError('Nothing to change.', code='invalid')
    call(ctx, 'session-set', arguments)
    return {'message': 'Speed limits changed.', 'changed': sorted(k for k in SPEED_KEYS if k in payload)}


def alt_speed(payload, ctx):
    enabled = payload.get('enabled')
    if not isinstance(enabled, bool):
        raise ActionError('"enabled" must be true or false', code='invalid')
    call(ctx, 'session-set', {'alt-speed-enabled': enabled})
    return {'enabled': enabled,
            'message': 'Alternative speeds are on.' if enabled else 'Alternative speeds are off.'}


def set_credentials(payload, ctx):
    username = payload.get('username')
    password = payload.get('password')
    if not isinstance(username, str) or not isinstance(password, str) or not password or \
            len(username) > 256 or len(password) > 256 or ':' in username:
        raise ActionError('Give a user name (no ":") and a password.', code='invalid')
    conf = config(ctx)
    try:
        rpc(conf, 'session-get', {'fields': ['version']}, (username, password))
    except ActionError as error:
        if error.code == 'auth':
            raise ActionError('Transmission does not accept that user name and password.', code='auth')
        raise
    path = credentials_path(ctx)
    fd = os.open(path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as handle:
        json.dump({'username': username, 'password': password}, handle)
    os.replace(path + '.tmp', path)
    return {'message': 'Password accepted.'}


def forget_credentials(payload, ctx):
    try:
        os.remove(credentials_path(ctx))
    except FileNotFoundError:
        pass
    return {'message': 'Password forgotten.'}


ACTIONS = {'list': list_torrents, 'start': start, 'stop': stop, 'add': add, 'remove': remove,
           'set_speed': set_speed, 'alt_speed': alt_speed, 'set_credentials': set_credentials,
           'forget_credentials': forget_credentials}
