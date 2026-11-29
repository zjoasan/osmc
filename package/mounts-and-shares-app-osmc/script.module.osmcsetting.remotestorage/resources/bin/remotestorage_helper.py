#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
    Privileged backend for script.module.osmcsetting.remotestorage

    Runs as root via `sudo -n /usr/bin/python3 remotestorage_helper.py <action>`.
    Reads one JSON object on stdin and writes one JSON object on stdout:
        {"ok": true, ...}   or   {"ok": false, "error": "..."}

    Actions: version, list, check, store, delete, discover
    Kinds:   "mount" (SMB/NFS client mounts) and "share" (Samba/NFS server shares)

    Everything arriving here is validated again: the Kodi side is not trusted.
    No shell is ever used; all commands are argument lists.

    What it manages (and nothing else):
        /etc/systemd/system/<escaped-path>.mount / .automount   (files carrying MARKER)
        /etc/remotestorage/<name>.cred                          (SMB credentials, 0600)
        /etc/samba/smb-remotestorage.conf                       (+ one include line in smb-shares.conf)
        /etc/exports.d/remotestorage.exports

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import fcntl
import ipaddress
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import traceback

VERSION = '1.0.0'

MARKER = '# Managed by script.module.osmcsetting.remotestorage (My OSMC > Remote Storage)'
META = '# remotestorage-meta: '

PATHS = {
    'unit_dir': '/etc/systemd/system',
    'cred_dir': '/etc/remotestorage',
    'smb_shares_conf': '/etc/samba/smb-shares.conf',
    'smb_own_conf': '/etc/samba/smb-remotestorage.conf',
    'nfs_exports': '/etc/exports.d/remotestorage.exports',
    'run_dir': '/run',
    'lock': '/run/remotestorage.lock',
}

MOUNT_ROOTS = ('/mnt', '/media')
FORBIDDEN_SHARE_ROOTS = ('/bin', '/boot', '/dev', '/etc', '/lib', '/lib64', '/proc', '/root',
                         '/run', '/sbin', '/sys', '/usr', '/var', '/tmp')
RESERVED_SMB_NAMES = ('global', 'homes', 'printers', 'print$', 'ipc$')

CIFS_VERS = ('', '3.1.1', '3.0', '2.1', '2.0', '1.0')
NFS_VERS = ('4', '4.2', '4.1', '3')

NFS_FLAG_OPTS = {
    'sync', 'async', 'subtree_check', 'no_subtree_check', 'secure', 'insecure',
    'root_squash', 'no_root_squash', 'all_squash', 'no_all_squash', 'crossmnt',
    'nohide', 'wdelay', 'no_wdelay',
}
RE_NFS_VALUE_OPT = re.compile(r'^(anonuid=\d{1,10}|anongid=\d{1,10}|fsid=(\d{1,10}|root|[0-9a-fA-F-]{36}))$')

RE_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$')
RE_HOST = re.compile(r'^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]{0,62})(\.[A-Za-z0-9]([A-Za-z0-9-]{0,62}))*\.?$')
RE_LOCAL = re.compile(r'^/[A-Za-z0-9._/-]+$')
RE_REMOTE_PART = re.compile(r'^[^/\\%"\'\x00-\x1f\x7f]+$')
RE_USER = re.compile(r'^[A-Za-z0-9._@$-]{1,64}$')
RE_DOMAIN = re.compile(r'^[A-Za-z0-9._-]{0,64}$')
RE_MOUNT_OPTS = re.compile(r'^[A-Za-z0-9_=.,:/+-]*$')
RE_SHARE_PATH = re.compile(r'^/[A-Za-z0-9._/ +()&,-]+$')
RE_SMB_USERS = re.compile(r'^[A-Za-z0-9._@+ ,-]*$')
RE_NFS_CLIENT = re.compile(r'^[A-Za-z0-9.*?:/\[\]_-]+$')
BLOCKED_MOUNT_OPTS = ('credentials', 'password', 'pass', 'user', 'username', 'domain', 'guest')


class Err(Exception):
    """An error with a message meant for the user."""


# --------------------------------------------------------------------------- utilities

def run(cmd, timeout=30, stdin=None):
    """Run a command (never through a shell). Returns (rc, stdout, stderr)."""
    try:
        proc = subprocess.run(cmd, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=timeout)
    except FileNotFoundError:
        return 127, '', '%s: command not found' % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, '', 'timed out after %d seconds' % timeout
    return proc.returncode, proc.stdout, proc.stderr


def which(name):
    found = shutil.which(name)
    if found:
        return found
    for folder in ('/sbin', '/usr/sbin', '/bin', '/usr/bin'):
        candidate = os.path.join(folder, name)
        if os.path.exists(candidate):
            return candidate
    return None


def last_line(text, default=''):
    lines = [line.strip() for line in (text or '').strip().splitlines() if line.strip()]
    return lines[-1] if lines else default


def atomic_write(path, content, mode=0o644):
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix='.remotestorage-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(content)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_text(path):
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            return handle.read()
    except (IOError, OSError):
        return None


def remove_file(path):
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def owner():
    """The unprivileged user that should own mounted files (normally osmc)."""
    candidates = [os.environ.get('SUDO_USER'), 'osmc']
    for name in candidates:
        if name and name != 'root':
            try:
                entry = pwd.getpwnam(name)
                return entry.pw_name, entry.pw_uid, entry.pw_gid
            except KeyError:
                continue
    return 'osmc', 1000, 1000


def yes_no(value):
    return 'yes' if value else 'no'


def read_meta_lines(text):
    """Yield the JSON metadata objects found in a managed file."""
    for line in (text or '').splitlines():
        if line.startswith(META):
            try:
                data = json.loads(line[len(META):])
            except ValueError:
                continue
            if isinstance(data, dict):
                yield data


# --------------------------------------------------------------------------- validation

def v_text(value, field, required=False, maxlen=255, strip=True):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise Err('%s: invalid value' % field)
    if strip:
        value = value.strip()
    if required and not value:
        raise Err('%s is required' % field)
    if len(value) > maxlen:
        raise Err('%s is too long (max %d characters)' % (field, maxlen))
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise Err('%s contains control characters' % field)
    return value


def v_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def v_choice(value, choices, field):
    value = '' if value is None else str(value).strip()
    if value not in choices:
        raise Err('%s: unsupported value "%s"' % (field, value))
    return value


def v_name(value):
    value = v_text(value, 'Name', required=True, maxlen=32)
    if not RE_NAME.match(value):
        raise Err('Name: use letters, digits, "-" and "_" only (max 32, starting with a letter or digit)')
    return value


def v_host(value):
    value = v_text(value, 'Server', required=True, maxlen=253)
    try:
        ipaddress.ip_address(value)
        return value
    except ValueError:
        pass
    if not RE_HOST.match(value):
        raise Err('Server: "%s" is not a valid hostname or IP address' % value)
    return value


def v_mountpoint(value):
    value = v_text(value, 'Mount point', required=True)
    path = os.path.normpath(value)
    if not RE_LOCAL.match(path):
        raise Err('Mount point: use letters, digits, ".", "-", "_" and "/" only')
    if not any(path.startswith(root + '/') for root in MOUNT_ROOTS):
        raise Err('Mount point must be a folder inside /mnt or /media')
    return path


def v_remote_parts(value, field):
    parts = [part for part in value.split('/') if part]
    for part in parts:
        if part in ('.', '..') or not RE_REMOTE_PART.match(part):
            raise Err('%s: "%s" contains characters that are not allowed' % (field, part))
    return parts


def v_cifs_remote(value):
    value = v_text(value, 'Share', required=True)
    parts = v_remote_parts(value, 'Share')
    if not parts:
        raise Err('Share is required')
    return '/'.join(parts)


def v_nfs_remote(value):
    value = v_text(value, 'Export path', required=True)
    if not value.startswith('/'):
        raise Err('Export path must start with "/", e.g. /volume1/video')
    return '/' + '/'.join(v_remote_parts(value, 'Export path'))


def v_user(value):
    value = v_text(value, 'Username', maxlen=64)
    if value and not RE_USER.match(value):
        raise Err('Username contains characters that are not allowed')
    return value


def v_domain(value):
    value = v_text(value, 'Domain', maxlen=64)
    if not RE_DOMAIN.match(value):
        raise Err('Domain contains characters that are not allowed')
    return value


def v_password(value):
    """None means: keep the stored password."""
    if value is None:
        return None
    return v_text(value, 'Password', maxlen=256, strip=False)


def v_mount_opts(value):
    value = v_text(value, 'Extra options').replace(' ', '')
    if not RE_MOUNT_OPTS.match(value):
        raise Err('Extra options contain characters that are not allowed')
    tokens = [token for token in value.split(',') if token]
    for token in tokens:
        if token.split('=', 1)[0].lower() in BLOCKED_MOUNT_OPTS:
            raise Err('Extra options: set "%s" with the fields above instead' % token.split('=', 1)[0])
    return ','.join(tokens)


def v_share_path(value):
    value = v_text(value, 'Folder', required=True)
    path = os.path.normpath(value)
    if not RE_SHARE_PATH.match(path):
        raise Err('Folder contains characters that are not allowed')
    if path == '/' or any(path == root or path.startswith(root + '/') for root in FORBIDDEN_SHARE_ROOTS):
        raise Err('Sharing %s is not allowed' % path)
    if not os.path.isdir(path):
        raise Err('Folder %s does not exist' % path)
    return path


def v_smb_users(value):
    value = v_text(value, 'Allowed users')
    if not RE_SMB_USERS.match(value):
        raise Err('Allowed users contains characters that are not allowed')
    return ' '.join(value.replace(',', ' ').split())


def v_comment(value):
    return v_text(value, 'Comment', maxlen=100)


def v_nfs_clients(value):
    value = v_text(value, 'Allowed clients', required=True)
    tokens = value.replace(',', ' ').split()
    for token in tokens:
        if token.startswith('-') or not RE_NFS_CLIENT.match(token):
            raise Err('Allowed clients: "%s" is not a valid host or network' % token)
        if '/' in token:
            try:
                ipaddress.ip_network(token, strict=False)
            except ValueError:
                raise Err('Allowed clients: "%s" is not a valid network' % token)
    if not tokens:
        raise Err('Allowed clients is required')
    return ' '.join(tokens)


def v_nfs_opts(value):
    value = v_text(value, 'Export options').replace(' ', '')
    tokens = [token for token in value.split(',') if token]
    for token in tokens:
        if token in ('rw', 'ro'):
            raise Err('Export options: use the Read-only field instead of "%s"' % token)
        if token not in NFS_FLAG_OPTS and not RE_NFS_VALUE_OPT.match(token):
            raise Err('Export options: "%s" is not supported' % token)
    return ','.join(tokens)


def v_original(value):
    return v_name(value) if value else None


# --------------------------------------------------------------------------- mounts

MOUNT_META_KEYS = ('proto', 'name', 'server', 'remote', 'local', 'username', 'domain',
                   'vers', 'readonly', 'options')


def norm_mount(item):
    if not isinstance(item, dict):
        raise Err('Invalid mount data')
    proto = item.get('proto')
    if proto not in ('cifs', 'nfs'):
        raise Err('Type must be SMB/CIFS or NFS')
    mount = {
        'proto': proto,
        'name': v_name(item.get('name')),
        'server': v_host(item.get('server')),
        'remote': v_cifs_remote(item.get('remote')) if proto == 'cifs' else v_nfs_remote(item.get('remote')),
        'local': v_mountpoint(item.get('local')),
        'readonly': v_bool(item.get('readonly')),
        'options': v_mount_opts(item.get('options')),
        'username': '',
        'domain': '',
    }
    if proto == 'cifs':
        mount['username'] = v_user(item.get('username'))
        mount['domain'] = v_domain(item.get('domain'))
        mount['vers'] = v_choice(item.get('vers'), CIFS_VERS, 'Protocol version')
    else:
        mount['vers'] = v_choice(item.get('vers') or '4', NFS_VERS, 'Protocol version')
    return mount


def systemd_escape_path(path):
    """Pure-python `systemd-escape --path` (exact for the characters RE_LOCAL allows)."""
    path = path.strip('/')
    out = []
    for index, char in enumerate(path):
        if char == '/':
            out.append('-')
        elif char.isalnum() and char.isascii() or char in ':_' or (char == '.' and index > 0):
            out.append(char)
        else:
            out.append('\\x%02x' % ord(char))
    return ''.join(out)


def mount_what(mount):
    if mount['proto'] == 'cifs':
        return '//%s/%s' % (mount['server'], mount['remote'])
    server = '[%s]' % mount['server'] if ':' in mount['server'] else mount['server']
    return '%s:%s' % (server, mount['remote'])


def cred_path(name):
    return os.path.join(PATHS['cred_dir'], name + '.cred')


def cred_text(mount, password):
    text = 'username=%s\npassword=%s\n' % (mount['username'], password or '')
    if mount['domain']:
        text += 'domain=%s\n' % mount['domain']
    return text


def read_cred_password(name):
    text = read_text(cred_path(name)) if name else None
    for line in (text or '').splitlines():
        if line.startswith('password='):
            return line[len('password='):]
    return None


def mount_options(mount, credentials_file, for_check=False):
    _, uid, gid = owner()
    if mount['proto'] == 'cifs':
        opts = ['uid=%d' % uid, 'gid=%d' % gid, 'file_mode=0664', 'dir_mode=0775', 'iocharset=utf8']
        opts.append('credentials=%s' % credentials_file if mount['username'] else 'guest')
        if mount['vers']:
            opts.append('vers=%s' % mount['vers'])
    else:
        opts = ['vers=%s' % mount['vers'], 'soft', 'timeo=100', 'retrans=2']
    if mount['readonly'] or for_check:
        opts.append('ro')
    if not for_check:
        opts.append('_netdev')
    if mount['options']:
        opts.extend(mount['options'].split(','))
    return ','.join(opts)


def render_mount_unit(mount, options):
    meta = dict((key, mount[key]) for key in MOUNT_META_KEYS)
    what = mount_what(mount)
    return '\n'.join([
        MARKER,
        META + json.dumps(meta, sort_keys=True),
        '[Unit]',
        'Description=Remote storage %s (%s)' % (mount['name'], what),
        'After=network-online.target',
        'Wants=network-online.target',
        '',
        '[Mount]',
        'What=%s' % what,
        'Where=%s' % mount['local'],
        'Type=%s' % mount['proto'],
        'Options=%s' % options,
        'TimeoutSec=30',
        'ForceUnmount=yes',
        '',
    ])


def render_automount_unit(mount):
    return '\n'.join([
        MARKER,
        '[Unit]',
        'Description=Automount remote storage %s' % mount['name'],
        'After=network-online.target',
        'Wants=network-online.target',
        '',
        '[Automount]',
        'Where=%s' % mount['local'],
        'TimeoutIdleSec=0',
        '',
        '[Install]',
        'WantedBy=multi-user.target',
        '',
    ])


def unit_states(bases):
    if not bases:
        return {}
    units = []
    for base in bases:
        units += [base + '.automount', base + '.mount']
    _, out, _ = run(['systemctl', 'is-active'] + units, timeout=15)
    lines = out.split()
    states = {}
    for index, base in enumerate(bases):
        auto = lines[index * 2] if len(lines) > index * 2 else 'unknown'
        mnt = lines[index * 2 + 1] if len(lines) > index * 2 + 1 else 'unknown'
        if mnt == 'active':
            states[base] = 'mounted'
        elif 'failed' in (auto, mnt):
            states[base] = 'failed'
        elif auto == 'active':
            states[base] = 'ready'
        else:
            states[base] = 'disabled'
    return states


def managed_mounts(with_state=False):
    found = []
    unit_dir = PATHS['unit_dir']
    try:
        names = sorted(os.listdir(unit_dir))
    except OSError:
        names = []
    for filename in names:
        if not filename.endswith('.mount'):
            continue
        text = read_text(os.path.join(unit_dir, filename)) or ''
        if not text.startswith(MARKER):
            continue
        for meta in read_meta_lines(text):
            meta['unit'] = filename[:-len('.mount')]
            meta['has_password'] = read_cred_password(meta.get('name')) is not None
            found.append(meta)
            break
    if with_state:
        states = unit_states([meta['unit'] for meta in found])
        for meta in found:
            meta['state'] = states.get(meta['unit'], 'disabled')
    return found


def find_mount(name):
    for meta in managed_mounts():
        if meta.get('name') == name:
            return meta
    return None


def mount_conflicts(mount, original):
    old_local = None
    for other in managed_mounts():
        if other.get('name') == original:
            old_local = other.get('local')
            continue
        if other.get('name') == mount['name']:
            raise Err('A mount named "%s" already exists' % mount['name'])
        if other.get('local') == mount['local']:
            raise Err('%s is already used by mount "%s"' % (mount['local'], other.get('name')))
    if os.path.ismount(mount['local']) and mount['local'] != old_local:
        raise Err('%s is already a mount point (used by something else)' % mount['local'])
    warnings = []
    if os.path.isdir(mount['local']) and not os.path.ismount(mount['local']):
        try:
            if os.listdir(mount['local']):
                warnings.append('%s is not empty: its contents will be hidden while mounted.' % mount['local'])
        except OSError:
            pass
    return warnings


CIFS_ERRORS = {
    2: 'Share not found - check the share name.',
    6: 'No such device or address - check the server and share name.',
    11: 'Resource temporarily unavailable - try again.',
    13: 'Permission denied - check username, password and the share permissions.',
    22: 'Invalid argument - try another protocol version or remove extra options.',
    95: 'Operation not supported - try another protocol version.',
    111: 'Connection refused - is SMB enabled on the server?',
    112: 'Host is down - or the server does not support the chosen SMB version.',
    113: 'No route to host - check the server address.',
    115: 'The server did not answer (timeout).',
}


def explain_mount_error(proto, rc, message):
    text = message or ''
    low = text.lower()
    hint = None
    if rc == 124:
        hint = 'The server did not answer in time.'
    elif proto == 'cifs':
        match = re.search(r'mount error\((\d+)\)', text)
        if match:
            hint = CIFS_ERRORS.get(int(match.group(1)))
        if 'resolve' in low:
            hint = 'Could not resolve the server name - try its IP address.'
    else:
        if 'access denied' in low:
            hint = 'Access denied by the server - allow this device\'s IP address in the NFS export rules.'
        elif 'no such file' in low:
            hint = 'Export path not found on the server.'
        elif 'protocol not supported' in low or 'requested nfs version' in low:
            hint = 'The server does not support this NFS version - try another one.'
        elif 'timed out' in low or 'timeout' in low:
            hint = 'The server is not responding.'
        elif 'wrong fs type' in low or 'bad option' in low:
            hint = 'NFS client tools missing? sudo apt install nfs-common'
    first = last_line(text, 'mount failed (code %d)' % rc)
    return first + (' - ' + hint if hint else '')


def require_client_tool(proto):
    tool, package = ('mount.cifs', 'cifs-utils') if proto == 'cifs' else ('mount.nfs', 'nfs-common')
    if not which(tool):
        raise Err('%s is missing - install it with: sudo apt install %s' % (tool, package))


def resolve_password(mount, password, original):
    if mount['proto'] != 'cifs' or not mount['username']:
        return ''
    if password is None:
        stored = read_cred_password(original) if original else None
        return stored or ''
    return password


def check_mount(payload):
    item = payload.get('item') or {}
    mount = norm_mount(item)
    original = v_original(payload.get('original'))
    password = resolve_password(mount, v_password(item.get('password')), original)
    warnings = mount_conflicts(mount, original)
    require_client_tool(mount['proto'])

    tmpdir = tempfile.mkdtemp(prefix='remotestorage-check-', dir=PATHS['run_dir'])
    credentials = None
    mounted = False
    try:
        if mount['proto'] == 'cifs' and mount['username']:
            fd, credentials = tempfile.mkstemp(prefix='remotestorage-cred-', dir=PATHS['run_dir'])
            with os.fdopen(fd, 'w') as handle:
                handle.write(cred_text(mount, password))
        options = mount_options(mount, credentials, for_check=True)
        rc, out, err = run(['mount', '-t', mount['proto'], mount_what(mount), tmpdir, '-o', options], timeout=40)
        if rc != 0:
            raise Err(explain_mount_error(mount['proto'], rc, err or out))
        mounted = True
        try:
            count = len(os.listdir(tmpdir))
            message = 'Connected to %s - %d item(s) visible.' % (mount_what(mount), count)
        except OSError as error:
            message = 'Connected to %s, but the folder could not be read: %s' % (mount_what(mount), error)
            warnings.append('Check the permissions on the server.')
        return {'message': message, 'warnings': warnings}
    finally:
        if mounted:
            rc, _, _ = run(['umount', tmpdir], timeout=20)
            if rc != 0:
                run(['umount', '-l', tmpdir], timeout=20)
        try:
            os.rmdir(tmpdir)
        except OSError:
            pass
        if credentials:
            remove_file(credentials)


def stop_units(base):
    run(['systemctl', 'stop', base + '.automount', base + '.mount'], timeout=40)


def remove_units(base):
    run(['systemctl', 'disable', base + '.automount'], timeout=20)
    for suffix in ('.mount', '.automount'):
        remove_file(os.path.join(PATHS['unit_dir'], base + suffix))
    run(['systemctl', 'reset-failed', base + '.automount', base + '.mount'], timeout=10)


def remove_empty_dir(path):
    try:
        if path and not os.path.ismount(path) and any(path.startswith(r + '/') for r in MOUNT_ROOTS):
            os.rmdir(path)
    except OSError:
        pass


def store_mount(payload):
    item = payload.get('item') or {}
    mount = norm_mount(item)
    original = v_original(payload.get('original'))
    old = find_mount(original) if original else None
    if original and not old:
        raise Err('Mount "%s" no longer exists' % original)
    password = resolve_password(mount, v_password(item.get('password')), original)
    warnings = mount_conflicts(mount, original)

    base = systemd_escape_path(mount['local'])
    unit_dir = PATHS['unit_dir']

    if old:
        stop_units(old['unit'])

    os.makedirs(mount['local'], mode=0o755, exist_ok=True)

    credentials = cred_path(mount['name'])
    if mount['proto'] == 'cifs' and mount['username']:
        os.makedirs(PATHS['cred_dir'], mode=0o700, exist_ok=True)
        atomic_write(credentials, cred_text(mount, password), 0o600)
    else:
        remove_file(credentials)
    if old and old['name'] != mount['name']:
        remove_file(cred_path(old['name']))

    atomic_write(os.path.join(unit_dir, base + '.mount'),
                 render_mount_unit(mount, mount_options(mount, credentials)))
    atomic_write(os.path.join(unit_dir, base + '.automount'), render_automount_unit(mount))

    if old and old['unit'] != base:
        remove_units(old['unit'])
        remove_empty_dir(old.get('local'))

    run(['systemctl', 'daemon-reload'], timeout=30)
    rc, out, err = run(['systemctl', 'enable', '--now', base + '.automount'], timeout=30)
    if rc != 0:
        raise Err('Saved, but systemd could not start the automount: %s' % last_line(err or out))

    rc, out, err = run(['systemctl', 'start', base + '.mount'], timeout=45)
    if rc == 0:
        message = 'Stored and mounted at %s.' % mount['local']
    else:
        _, journal, _ = run(['journalctl', '-u', base + '.mount', '-n', '3', '--no-pager', '-o', 'cat'], timeout=10)
        message = 'Stored at %s.' % mount['local']
        warnings.append('Mounting failed right now (%s). It will be retried on access.'
                        % last_line(journal or err or out, 'unknown error'))
    return {'message': message, 'warnings': warnings, 'name': mount['name']}


def delete_mount(payload):
    name = v_name(payload.get('name'))
    old = find_mount(name)
    if not old:
        raise Err('Mount "%s" does not exist' % name)
    stop_units(old['unit'])
    remove_units(old['unit'])
    remove_file(cred_path(name))
    run(['systemctl', 'daemon-reload'], timeout=30)
    remove_empty_dir(old.get('local'))
    return {'message': 'Mount "%s" removed.' % name}


# --------------------------------------------------------------------------- shares

SHARE_META_KEYS = {
    'smb': ('proto', 'name', 'path', 'readonly', 'guest', 'users', 'comment'),
    'nfs': ('proto', 'name', 'path', 'readonly', 'clients', 'options'),
}


def norm_share(item):
    if not isinstance(item, dict):
        raise Err('Invalid share data')
    proto = item.get('proto')
    if proto not in ('smb', 'nfs'):
        raise Err('Type must be Samba or NFS')
    share = {
        'proto': proto,
        'name': v_name(item.get('name')),
        'path': v_share_path(item.get('path')),
        'readonly': v_bool(item.get('readonly')),
    }
    if proto == 'smb':
        share['guest'] = v_bool(item.get('guest'))
        share['users'] = v_smb_users(item.get('users'))
        share['comment'] = v_comment(item.get('comment'))
    else:
        share['clients'] = v_nfs_clients(item.get('clients'))
        share['options'] = v_nfs_opts(item.get('options'))
    return share


def load_shares(proto):
    path = PATHS['smb_own_conf'] if proto == 'smb' else PATHS['nfs_exports']
    shares = []
    for meta in read_meta_lines(read_text(path)):
        meta['proto'] = proto
        shares.append(meta)
    return shares


def render_smb(shares):
    user, _, _ = owner()
    out = [MARKER, '# Regenerated by the Remote Storage module - manual edits will be lost.', '']
    for share in shares:
        meta = dict((key, share.get(key)) for key in SHARE_META_KEYS['smb'])
        out.append(META + json.dumps(meta, sort_keys=True))
        out.append('[%s]' % share['name'])
        out.append('    path = %s' % share['path'])
        if share.get('comment'):
            out.append('    comment = %s' % share['comment'])
        out.append('    browseable = yes')
        out.append('    read only = %s' % yes_no(share.get('readonly')))
        out.append('    guest ok = %s' % yes_no(share.get('guest')))
        if share.get('guest'):
            if not share.get('readonly'):
                out.append('    force user = %s' % user)
        elif share.get('users'):
            out.append('    valid users = %s' % share['users'])
        out.append('    hide files = /$RECYCLE.BIN/System Volume Information/desktop.ini/thumbs.db/')
        out.append('')
    return '\n'.join(out) + '\n'


def nfs_options(share):
    opts = ['ro' if share.get('readonly') else 'rw']
    opts += [opt for opt in (share.get('options') or '').split(',') if opt]
    if not any(opt in ('sync', 'async') for opt in opts):
        opts.append('sync')
    if not any(opt in ('subtree_check', 'no_subtree_check') for opt in opts):
        opts.append('no_subtree_check')
    return ','.join(opts)


def render_nfs(shares):
    out = [MARKER, '# Regenerated by the Remote Storage module - manual edits will be lost.', '']
    for share in shares:
        meta = dict((key, share.get(key)) for key in SHARE_META_KEYS['nfs'])
        path = '"%s"' % share['path'] if ' ' in share['path'] else share['path']
        options = nfs_options(share)
        out.append(META + json.dumps(meta, sort_keys=True))
        out.append(path + ' ' + ' '.join('%s(%s)' % (client, options) for client in share['clients'].split()))
        out.append('')
    return '\n'.join(out) + '\n'


def smbd_running():
    rc, _, _ = run(['pgrep', '-x', 'smbd'], timeout=5)
    return rc == 0


def nfs_exported_paths():
    rc, out, _ = run(['exportfs', '-v'], timeout=10)
    if rc != 0:
        return set()
    paths = set()
    for line in out.splitlines():
        if line.startswith('/') or line.startswith('"'):
            paths.add(line.split()[0].strip('"').replace('\\040', ' '))
    return paths


def list_shares():
    shares = load_shares('smb') + load_shares('nfs')
    smb_up = smbd_running() if any(s['proto'] == 'smb' for s in shares) else False
    exported = nfs_exported_paths() if any(s['proto'] == 'nfs' for s in shares) else set()
    for share in shares:
        if share['proto'] == 'smb':
            share['state'] = 'shared' if smb_up else 'inactive'
        else:
            share['state'] = 'shared' if share.get('path') in exported else 'inactive'
    return sorted(shares, key=lambda s: s.get('name', '').lower())


def other_smb_share_names():
    """Share names defined outside this module (osmc, automount template, user shares...)."""
    rc, out, _ = run(['testparm', '-s', '--suppress-prompt'], timeout=20)
    if rc != 0:
        return set()
    names = set(match.group(1).lower() for match in re.finditer(r'^\[(.+)\]\s*$', out, re.M))
    names.discard('global')
    return names - set(s['name'].lower() for s in load_shares('smb'))


def testparm_file(content):
    fd, tmp = tempfile.mkstemp(prefix='remotestorage-smb-', dir=PATHS['run_dir'])
    try:
        with os.fdopen(fd, 'w') as handle:
            handle.write('[global]\n' + content)
        rc, out, err = run(['testparm', '-s', '--suppress-prompt', tmp], timeout=20)
        problems = [line for line in err.splitlines()
                    if 'unknown parameter' in line.lower() or 'error' in line.lower()]
        if rc != 0 or problems:
            raise Err('Samba rejected the configuration: %s' % (problems[0] if problems else last_line(err)))
    finally:
        remove_file(tmp)


def share_conflicts(share, original, current):
    for other in current:
        if other.get('name') == original:
            continue
        if other.get('name', '').lower() == share['name'].lower():
            raise Err('A share named "%s" already exists' % share['name'])
        if share['proto'] == 'nfs' and other['proto'] == 'nfs' and other.get('path') == share['path']:
            raise Err('%s is already exported by "%s"' % (share['path'], other.get('name')))
    if share['proto'] == 'smb':
        if share['name'].lower() in RESERVED_SMB_NAMES:
            raise Err('"%s" is a reserved Samba share name' % share['name'])
        if share['name'].lower() in other_smb_share_names():
            raise Err('A Samba share named "%s" is already defined elsewhere in the Samba configuration'
                      % share['name'])


def require_server_tool(proto):
    if proto == 'smb':
        if not which('smbd') or not which('testparm'):
            raise Err('Samba is not installed - install "Samba (SMB) Server" from My OSMC > App Store')
    elif not which('exportfs'):
        raise Err('The NFS server is not installed - install it with: sudo apt install nfs-kernel-server')


def merged_shares(share, original):
    """All managed shares with `share` replacing `original` (or added)."""
    current = load_shares('smb') + load_shares('nfs')
    share_conflicts(share, original, current)
    drop = set(n for n in (original, share['name']) if n)
    result = {'smb': [], 'nfs': []}
    for other in current:
        if other.get('name') not in drop:
            result[other['proto']].append(other)
    result[share['proto']].append(share)
    for proto in result:
        result[proto].sort(key=lambda s: s.get('name', '').lower())
    return result


def share_warnings(share):
    warnings = []
    if share['path'].startswith('/media/'):
        warnings.append('%s is on a removable drive: the share only works while it is plugged in.' % share['path'])
    if share['proto'] == 'smb' and not smbd_running():
        warnings.append('Samba is not running - enable it in My OSMC > Services.')
    if share['proto'] == 'nfs':
        rc, out, _ = run(['systemctl', 'is-active', 'nfs-server'], timeout=10)
        if out.strip() != 'active':
            warnings.append('The NFS server is not running - start it with: sudo systemctl enable --now nfs-server')
    return warnings


def check_share(payload):
    share = norm_share(payload.get('item') or {})
    original = v_original(payload.get('original'))
    require_server_tool(share['proto'])
    merged = merged_shares(share, original)
    if share['proto'] == 'smb':
        testparm_file(render_smb(merged['smb']))
        message = 'Folder %s exists and the Samba configuration is valid.' % share['path']
    else:
        message = 'Folder %s exists; it will be exported to %s.' % (share['path'], share['clients'])
    return {'message': message, 'warnings': share_warnings(share)}


def ensure_smb_include():
    path = PATHS['smb_shares_conf']
    own = PATHS['smb_own_conf']
    content = read_text(path) or ''
    if re.search(r'^\s*include\s*=\s*' + re.escape(own) + r'\s*$', content, re.M):
        return
    if content and not content.endswith('\n'):
        content += '\n'
    content += '\n# Added by the Remote Storage module (My OSMC)\ninclude = %s\n' % own
    atomic_write(path, content, 0o644)


def apply_smb(shares, warnings, check_name=None):
    atomic_write(PATHS['smb_own_conf'], render_smb(shares), 0o644)
    ensure_smb_include()
    if check_name:
        rc, out, _ = run(['testparm', '-s', '--suppress-prompt'], timeout=20)
        if rc == 0 and ('[%s]' % check_name) not in out:
            warnings.append('Samba does not load %s. If you use /etc/samba/smb-local.conf, add: include = %s'
                            % (PATHS['smb_own_conf'], PATHS['smb_own_conf']))
    if smbd_running():
        rc, out, err = run(['smbcontrol', 'smbd', 'reload-config'], timeout=20)
        if rc != 0:
            warnings.append('Samba did not reload: %s' % last_line(err or out))


def apply_nfs(shares):
    path = PATHS['nfs_exports']
    previous = read_text(path)
    atomic_write(path, render_nfs(shares), 0o644)
    rc, out, err = run(['exportfs', '-ra'], timeout=30)
    if rc != 0:
        if previous is None:
            remove_file(path)
        else:
            atomic_write(path, previous, 0o644)
        run(['exportfs', '-ra'], timeout=30)
        raise Err('exportfs rejected the export: %s' % last_line(err or out))


def store_share(payload):
    share = norm_share(payload.get('item') or {})
    original = v_original(payload.get('original'))
    require_server_tool(share['proto'])
    old_proto = None
    if original:
        for other in load_shares('smb') + load_shares('nfs'):
            if other.get('name') == original:
                old_proto = other['proto']
        if not old_proto:
            raise Err('Share "%s" no longer exists' % original)
    merged = merged_shares(share, original)
    warnings = []
    if share['proto'] == 'smb':
        testparm_file(render_smb(merged['smb']))
        apply_smb(merged['smb'], warnings, check_name=share['name'])
    else:
        apply_nfs(merged['nfs'])
    if old_proto and old_proto != share['proto']:
        if old_proto == 'smb':
            apply_smb(merged['smb'], warnings)
        else:
            apply_nfs(merged['nfs'])
    warnings += share_warnings(share)
    return {'message': 'Share "%s" stored.' % share['name'], 'warnings': warnings, 'name': share['name']}


def delete_share(payload):
    name = v_name(payload.get('name'))
    for proto in ('smb', 'nfs'):
        shares = load_shares(proto)
        remaining = [s for s in shares if s.get('name') != name]
        if len(remaining) != len(shares):
            warnings = []
            if proto == 'smb':
                apply_smb(remaining, warnings)
            else:
                apply_nfs(remaining)
            return {'message': 'Share "%s" removed.' % name, 'warnings': warnings}
    raise Err('Share "%s" does not exist' % name)


# --------------------------------------------------------------------------- discovery

def discover(payload):
    proto = payload.get('proto')
    server = v_host(payload.get('server'))
    if proto == 'cifs':
        if not which('smbclient'):
            raise Err('smbclient is not installed - type the share name, or: sudo apt install smbclient')
        username = v_user(payload.get('username'))
        domain = v_domain(payload.get('domain'))
        original = v_original(payload.get('original'))
        password = v_password(payload.get('password'))
        if password is None:
            password = read_cred_password(original) or ''
        authfile = None
        try:
            cmd = ['smbclient', '-L', '//' + server, '-g']
            if username:
                fd, authfile = tempfile.mkstemp(prefix='remotestorage-auth-', dir=PATHS['run_dir'])
                with os.fdopen(fd, 'w') as handle:
                    handle.write('username = %s\npassword = %s\n' % (username, password))
                    if domain:
                        handle.write('domain = %s\n' % domain)
                cmd += ['-A', authfile]
            else:
                cmd += ['-N']
            rc, out, err = run(cmd, timeout=20)
        finally:
            if authfile:
                remove_file(authfile)
        items = []
        for line in out.splitlines():
            parts = line.split('|')
            if len(parts) >= 2 and parts[0] == 'Disk' and not parts[1].endswith('$'):
                label = parts[1] + (' - ' + parts[2] if len(parts) > 2 and parts[2] else '')
                items.append({'value': parts[1], 'label': label})
        if not items and rc != 0:
            raise Err('Could not list shares: %s' % last_line(err or out))
        return {'items': items}
    if proto == 'nfs':
        if not which('showmount'):
            raise Err('showmount is not installed - type the export path, or: sudo apt install nfs-common')
        rc, out, err = run(['showmount', '-e', '--no-headers', server], timeout=20)
        if rc != 0:
            raise Err('Could not list exports: %s (NFSv4-only servers do not answer this; type the path)'
                      % last_line(err or out))
        items = []
        for line in out.splitlines():
            if line.strip():
                path = line.split()[0]
                items.append({'value': path, 'label': line.strip()})
        return {'items': items}
    raise Err('Unknown type')


# --------------------------------------------------------------------------- dispatch

def kind_of(payload):
    kind = payload.get('kind')
    if kind not in ('mount', 'share'):
        raise Err('Unknown kind "%s"' % kind)
    return kind


def action_list(payload):
    if kind_of(payload) == 'mount':
        return {'items': managed_mounts(with_state=True)}
    return {'items': list_shares()}


def action_check(payload):
    return check_mount(payload) if kind_of(payload) == 'mount' else check_share(payload)


def action_store(payload):
    return store_mount(payload) if kind_of(payload) == 'mount' else store_share(payload)


def action_delete(payload):
    return delete_mount(payload) if kind_of(payload) == 'mount' else delete_share(payload)


ACTIONS = {
    'version': lambda payload: {'version': VERSION},
    'list': action_list,
    'check': action_check,
    'store': action_store,
    'delete': action_delete,
    'discover': discover,
}
LOCKED_ACTIONS = ('store', 'delete')


def main(argv):
    action = argv[1] if len(argv) > 1 else ''
    lock = None
    try:
        if os.geteuid() != 0:
            raise Err('The helper must run as root (via sudo)')
        handler = ACTIONS.get(action)
        if not handler:
            raise Err('Unknown action "%s"' % action)
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            raise Err('Invalid request')
        if action in LOCKED_ACTIONS:
            lock = open(PATHS['lock'], 'w')
            fcntl.flock(lock, fcntl.LOCK_EX)
        result = handler(payload) or {}
        result['ok'] = True
    except Err as error:
        result = {'ok': False, 'error': str(error)}
    except ValueError as error:
        result = {'ok': False, 'error': 'Invalid request: %s' % error}
    except Exception as error:  # report, never crash silently
        result = {'ok': False, 'error': 'Internal error: %s' % error, 'trace': traceback.format_exc()}
    finally:
        if lock:
            lock.close()
    sys.stdout.write(json.dumps(result))
    sys.stdout.flush()
    return 0 if result.get('ok') else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
