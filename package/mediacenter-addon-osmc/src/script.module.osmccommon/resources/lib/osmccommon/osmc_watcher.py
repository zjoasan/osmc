# -*- coding: utf-8 -*-
"""
    Copyright (C) 2014-2026 OSMC

    This file is part of script.module.osmccommon

    SPDX-License-Identifier: GPL-2.0-or-later
    See LICENSES/GPL-2.0-or-later for more information.

    Base of a module's folder watcher (<module>/watcher.py, class Watcher). The My OSMC
    settings service calls poll() every few seconds; while the module's folder shows, it
    redraws the folder when what the folder shows changed without the folder doing it
    (a job that ran in the background, a change over SSH, a daemon that stopped).

    A module only says what "what the folder shows" is:

        class Watcher(FolderWatcher):
            MODULE_ID = 'osmcmyapp'
            INTERVAL = 5

            def signature(self):
                return actiond_stamp('myapp'), ...

    The folder redrawing itself after a change made from it (osmc_ui.refresh_folder) is
    seen, so that state is taken as known instead of being redrawn a second time. Nothing is
    redrawn while a dialog is open; the change is still there at the next check.
"""

import time
from urllib.parse import parse_qsl

import xbmc

from . import osmc_actions
from .osmc_folder import BASE_URL
from .osmc_ui import HOME, refreshed_property


def folder_params(folder_path):
    """The query of a My OSMC folder path as a dict, or None for any other folder."""
    if not folder_path.startswith(BASE_URL):
        return None
    return dict(parse_qsl(folder_path[len(BASE_URL):].lstrip('?')))


def actiond_stamp(group):
    """When osmc-actiond last changed something for the group: no request, no root."""
    return osmc_actions.changed_stamp(group)


class FolderWatcher(object):

    MODULE_ID = None
    INTERVAL = 5  # seconds between checks while the folder shows

    def __init__(self):
        self.signature_now = None
        self.last_check = 0
        self.refreshed = HOME.getProperty(refreshed_property(self.MODULE_ID))

    def showing(self, params):
        """Whether the folder showing (its query as a dict) is one to watch."""
        return params.get('module') == self.MODULE_ID and 'action' not in params

    def signature(self):
        """What the folder shows, as far as it can be seen cheaply; compared between checks."""
        raise NotImplementedError

    def poll(self):
        params = folder_params(xbmc.getInfoLabel('Container.FolderPath'))
        if params is None or not self.showing(params):
            self.signature_now = None
            return

        now = time.time()
        if now - self.last_check < self.INTERVAL:
            return
        self.last_check = now

        current = self.signature()

        refreshed = HOME.getProperty(refreshed_property(self.MODULE_ID))
        if refreshed != self.refreshed:
            # the folder redrew itself after a change made from it: that state is known
            self.refreshed = refreshed
            self.signature_now = current
            return

        if self.signature_now is not None and current != self.signature_now:
            if xbmc.getCondVisibility('System.HasActiveModalDialog'):
                return
            xbmc.executebuiltin('Container.Refresh')
        self.signature_now = current
