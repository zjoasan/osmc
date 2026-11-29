# -*- coding: utf-8 -*-
"""
    Reading provider files on the Kodi side (works for local and network paths via xbmcvfs).

    - OpenVPN: files referenced by the .ovpn (ca ca.crt, tls-auth ta.key 1, ...) are read from
      the same folder and inlined, so the profile is one self-contained config.
    - WireGuard: a wg-quick .conf is parsed into the editor's fields.

    The functions take a `reader(path) -> bytes or None` so they can be tested without Kodi.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import base64
import posixpath
import re

OVPN_FILE_DIRECTIVES = ('ca', 'cert', 'key', 'tls-auth', 'tls-crypt', 'tls-crypt-v2', 'pkcs12',
                        'crl-verify', 'secret', 'dh', 'extra-certs')
DIRECTION_DIRECTIVES = ('tls-auth', 'secret')


def vfs_reader(path):
    import xbmcvfs
    if not xbmcvfs.exists(path):
        return None
    handle = xbmcvfs.File(path)
    try:
        return bytes(handle.readBytes())
    finally:
        handle.close()


def decode(data):
    return data.decode('utf-8', errors='replace') if data is not None else None


def profile_name_from(path):
    base = posixpath.basename(path.replace('\\', '/'))
    base = re.sub(r'\.(ovpn|conf)$', '', base, flags=re.I)
    name = re.sub(r'[^A-Za-z0-9_-]+', '-', base).strip('-_')[:32]
    return name


def import_ovpn(path, reader=vfs_reader):
    """Returns (text, info) where info has: missing (list), needs_auth (bool), remote (str)."""
    data = reader(path)
    if data is None:
        raise IOError(path)
    text = decode(data).replace('\r\n', '\n').replace('\r', '\n')
    folder = posixpath.dirname(path.replace('\\', '/'))
    out, missing = [], []
    in_block = False
    for line in text.split('\n'):
        stripped = line.strip()
        if re.match(r'^<[A-Za-z0-9-]+>$', stripped):
            in_block = True
        elif re.match(r'^</[A-Za-z0-9-]+>$', stripped):
            in_block = False
        tokens = stripped.split()
        if (not in_block and tokens and tokens[0].lower() in OVPN_FILE_DIRECTIVES and len(tokens) > 1
                and tokens[1] != '[inline]' and stripped[0] not in '#;'):
            directive = tokens[0].lower()
            filename = tokens[1].strip('"\'')
            if filename.startswith('/') or '://' in filename:
                ref = filename
            else:
                ref = posixpath.join(folder, filename)
            content = reader(ref)
            if content is None:
                missing.append(filename)
                out.append(line)
                continue
            if directive == 'pkcs12':
                body = base64.encodebytes(content).decode('ascii').strip()
            else:
                body = decode(content).replace('\r\n', '\n').strip('\n')
            out += ['<%s>' % directive, body, '</%s>' % directive]
            if directive in DIRECTION_DIRECTIVES and len(tokens) > 2:
                out.append('key-direction %s' % tokens[2])
            continue
        out.append(line)
    result = '\n'.join(out).strip('\n') + '\n'
    needs_auth = bool(re.search(r'^\s*(auth-user-pass\b|<auth-user-pass>)', result, re.M))
    remote = re.search(r'^[ \t]*remote[ \t]+(\S+)(?:[ \t]+(\d+))?', result, re.M)
    return result, {'missing': missing, 'needs_auth': needs_auth,
                    'remote': (remote.group(1) + (':' + remote.group(2) if remote.group(2) else ''))
                    if remote else ''}


WG_FIELDS = {
    ('interface', 'privatekey'): 'private_key',
    ('interface', 'address'): 'address',
    ('interface', 'dns'): 'dns',
    ('interface', 'mtu'): 'mtu',
    ('peer', 'publickey'): 'peer_public_key',
    ('peer', 'presharedkey'): 'preshared_key',
    ('peer', 'endpoint'): 'endpoint',
    ('peer', 'allowedips'): 'allowed_ips',
    ('peer', 'persistentkeepalive'): 'keepalive',
}
WG_LIST_FIELDS = ('address', 'dns', 'allowed_ips')


def parse_wireguard(text):
    """Returns (values, ignored). Only the first [Peer] is used (client profiles have one)."""
    values, ignored = {}, []
    section = None
    peers = 0
    for raw in text.replace('\r', '').split('\n'):
        line = raw.split('#', 1)[0].strip()
        if not line:
            continue
        header = re.match(r'^\[(\w+)\]$', line)
        if header:
            section = header.group(1).lower()
            if section == 'peer':
                peers += 1
            continue
        if section == 'peer' and peers > 1:
            continue
        key, sep, value = line.partition('=')
        if not sep:
            continue
        key, value = key.strip(), value.strip()
        field = WG_FIELDS.get((section, key.lower()))
        if not field:
            ignored.append(key)
            continue
        if field in WG_LIST_FIELDS and values.get(field):
            values[field] += ', ' + value
        else:
            values[field] = value
    if peers > 1:
        ignored.append('%d extra [Peer] sections' % (peers - 1))
    if 'dns' in values:
        # wg-quick allows search domains in DNS=; only IP addresses are used here
        servers = [p for p in re.split(r'[\s,]+', values['dns']) if re.match(r'^[0-9A-Fa-f:.]+$', p)]
        values['dns'] = ', '.join(servers)
    return values, ignored
