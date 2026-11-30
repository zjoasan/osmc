# -*- coding: utf-8 -*-
"""
    Run by the My OSMC settings service every few seconds: while the FCast folder shows,
    redraw it when FCast was turned on or off elsewhere (Kodi's add-on browser, osmc-action
    over SSH) or the receiver started or stopped listening. Needs no request to the
    backend and no root: the group's change stamp, Kodi's own add-on state and the port.

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import json
import socket

import xbmc

from osmccommon.osmc_watcher import FolderWatcher, actiond_stamp

PORT = 46899


def receiver_enabled():
    request = {'jsonrpc': '2.0', 'id': 1, 'method': 'Addons.GetAddonDetails',
               'params': {'addonid': 'service.fcast.receiver', 'properties': ['enabled']}}
    try:
        reply = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
        return bool(reply['result']['addon']['enabled'])
    except (ValueError, KeyError, TypeError):
        return None


def listening():
    try:
        with socket.create_connection(('127.0.0.1', PORT), timeout=0.3):
            return True
    except OSError:
        return False


class Watcher(FolderWatcher):
    MODULE_ID = 'osmcfcast'
    INTERVAL = 5

    def signature(self):
        return actiond_stamp('fcast'), receiver_enabled(), listening()
