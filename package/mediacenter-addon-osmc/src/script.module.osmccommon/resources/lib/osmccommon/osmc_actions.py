# -*- coding: utf-8 -*-
"""
    Copyright (C) 2014-2026 OSMC

    This file is part of script.module.osmccommon

    SPDX-License-Identifier: GPL-2.0-or-later
    See LICENSES/GPL-2.0-or-later for more information.

    My OSMC's side of osmc-actiond, the shared action backend (package osmc-actiond).
    The protocol itself lives in osmc_actiond_client (installed by osmc-actiond into the
    system's Python, which Kodi on OSMC uses), so Kodi and the osmc-action command share it.

        call(group, action, payload)       a quick action: its reply, or ActionError
        run_job(heading, group, action)    a slow one: a progress dialog while it runs, where
                                           Cancel leaves it running in the background (the
                                           backend then reports its end with a notification),
                                           and its result as a notification or a dialog
        changed_stamp(group)               when the group last changed something (watchers)
"""

import time

import xbmc
import xbmcgui

from . import osmc_ui
from .osmc_ui import common_lang

try:
    import osmc_actiond_client as client
except ImportError:  # osmc-actiond not installed: every call says so
    client = None

if client is not None:
    ActionError = client.ActionError
    Unavailable = client.Unavailable
else:
    class ActionError(Exception):

        def __init__(self, message, code='failed', reply=None):
            super(ActionError, self).__init__(message)
            self.code = code
            self.reply = reply or {}

    class Unavailable(ActionError):

        def __init__(self, message, reply=None):
            super(Unavailable, self).__init__(message, 'unavailable', reply)

MISSING = ('The OSMC action backend (osmc-actiond) is not installed. '
           'Install it with: sudo apt install osmc-actiond')

POLL_SECONDS = 0.4


def _client():
    if client is None:
        raise Unavailable(MISSING)
    return client


def installed():
    return client is not None and client.installed()


def call(group, action, payload=None, timeout=None):
    """Runs an action and waits for its reply (a dict with "ok": True); raises ActionError."""
    return _client().call(group, action, payload, timeout=timeout)


def changed_stamp(group):
    return client.changed_stamp(group) if client is not None else 0.0


def _percent(job, started, expected):
    """The job's own progress, or one guessed from the time it usually takes."""
    if job.get('progress') is not None:
        return int(job['progress'])
    elapsed = time.time() - started
    if expected:
        return min(95, int(100 * elapsed / float(expected)))
    return int(elapsed * 10) % 100  # no idea how long: keep the bar moving


def run_job(heading, group, action, payload=None, message='', expected=None, background=True,
            show_success=True):
    """Runs a slow action as a job behind Kodi's progress dialog. Returns the reply when it
    ended well, None when it failed (after saying why) or was left running in the background.

    expected     seconds it usually takes, for the bar when the job reports no progress
    background   Cancel leaves the job running (default); False: Cancel stops it
    show_success a notification (or the warnings) when it ended well
    """
    try:
        job = _client().submit(group, action, payload)
    except ActionError as error:
        osmc_ui.show_error(heading, error)
        return None

    dialog = xbmcgui.DialogProgress()
    hint = common_lang(osmc_ui.CANCEL_TO_BACKGROUND if background else osmc_ui.CANCEL)
    first = message or job.get('title') or common_lang(osmc_ui.WORKING)
    dialog.create(heading, '%s[CR][LIGHT]%s[/LIGHT]' % (first, hint) if background else first)
    started = time.time()
    monitor = xbmc.Monitor()
    try:
        while not client.finished(job):
            if dialog.iscanceled():
                if background:
                    client.detach(job['id'])
                    osmc_ui.notify(heading, common_lang(osmc_ui.IN_BACKGROUND))
                    return None
                job = client.cancel(job['id'])
                job = client.wait(job['id'], timeout=15, poll=POLL_SECONDS)
                break
            text = job.get('text') or first
            dialog.update(_percent(job, started, expected),
                          '%s[CR][LIGHT]%s[/LIGHT]' % (text, hint) if background else text)
            if monitor.waitForAbort(POLL_SECONDS):
                client.detach(job['id'])  # Kodi is closing: the backend reports the end
                return None
            job = client.job(job['id'])
    except ActionError as error:
        osmc_ui.show_error(heading, error)
        return None
    finally:
        dialog.close()

    try:
        reply = client.result_of(job)
    except ActionError as error:
        if error.code == 'cancelled':
            osmc_ui.notify(heading, common_lang(osmc_ui.CANCELLED))
        else:
            osmc_ui.show_error(heading, error)
        return None
    if show_success:
        osmc_ui.show_result(heading, reply.get('message') or common_lang(osmc_ui.DONE), reply.get('warnings'))
    return reply
