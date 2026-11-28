# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""Present OS-queued notifications inside Kodi."""

import glob
import json
import os
import threading
import time

import xbmc
import xbmcgui

SPOOL_DIR = "/var/lib/osmc/notifications"
POLL_SECONDS = 2
_LOG_TAG = "service.osmc.settings[notify]"

_ICONS = {
    "info": xbmcgui.NOTIFICATION_INFO,
    "warning": xbmcgui.NOTIFICATION_WARNING,
    "error": xbmcgui.NOTIFICATION_ERROR,
}

_seen_ids = set()
_started = False
_lock = threading.Lock()


def start():
    """Start the watcher once. Returns the thread, or None if already running."""
    global _started
    with _lock:
        if _started:
            return None
        _started = True
    thread = threading.Thread(target=_run, name="osmc-notify-watcher")
    thread.daemon = True
    thread.start()
    return thread


def _run():
    monitor = xbmc.Monitor()
    _log("watcher started")
    _drain(monitor)
    while not monitor.abortRequested():
        if monitor.waitForAbort(POLL_SECONDS):
            break
        _drain(monitor)
    _log("watcher stopped")


def _drain(monitor):
    files = sorted(glob.glob(os.path.join(SPOOL_DIR, "*.json")))
    now = time.time()
    for path in files:
        if monitor.abortRequested():
            return
        payload = _read(path)
        if payload is None:
            _quarantine(path)
            continue
        try:
            if _should_show(payload, now):
                _show(payload)
                notification_id = payload.get("id")
                if notification_id:
                    _seen_ids.add(notification_id)
        except Exception as exc:
            _log("failed to show %s: %s" % (path, exc), xbmc.LOGWARNING)
        finally:
            _remove(path)


def _read(path):
    try:
        with open(path, encoding="utf-8") as file:
            return json.load(file)
    except (OSError, ValueError):
        return None


def _should_show(payload, now):
    expires = payload.get("expires")
    if expires and now > expires:
        return False
    notification_id = payload.get("id")
    if notification_id and notification_id in _seen_ids:
        return False
    return True


def _show(payload):
    icon = payload.get("icon", "info")
    icon = _ICONS.get(icon, icon)
    xbmcgui.Dialog().notification(
        payload.get("heading", "OSMC"),
        payload.get("message", ""),
        icon,
        int(payload.get("time_ms", 6000)),
        False,
    )


def _remove(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _quarantine(path):
    try:
        os.rename(path, path + ".bad")
    except OSError:
        _remove(path)


def _log(message, level=None):
    if level is None:
        level = xbmc.LOGDEBUG
    xbmc.log("%s %s" % (_LOG_TAG, message), level)
