# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
"""Present OS-queued notifications inside Kodi.

osmc-notify drops one JSON file per notification into SPOOL_DIR; this watcher
shows them and removes the files. What happened to each one is kept in a
history file, one JSON line per notification:

    special://profile/addon_data/service.osmc.settings/notifications.log

    {"ts": "...", "outcome": "shown", "created": ..., "source": "nsvpn",
     "id": "...", "heading": "VPN", "message": "Connected: se-sto"}

outcome is shown, expired (its --ttl passed before Kodi could show it),
duplicate (its --id was shown already this Kodi session), failed or
unreadable. "ts" is when it was handled, "created" when it was queued.
The history is rotated at HISTORY_MAX_BYTES, keeping HISTORY_BACKUPS old
files, and only this thread writes it.
"""

import glob
import json
import logging
import logging.handlers
import os
import threading
import time
from datetime import datetime

import xbmc
import xbmcgui
import xbmcvfs

SPOOL_DIR = "/var/lib/osmc/notifications"
POLL_SECONDS = 2
_LOG_TAG = "service.osmc.settings[notify]"

HISTORY_DIR = xbmcvfs.translatePath("special://profile/addon_data/service.osmc.settings/")
HISTORY_FILE = os.path.join(HISTORY_DIR, "notifications.log")
HISTORY_MAX_BYTES = 512 * 1024
HISTORY_BACKUPS = 2
HISTORY_FIELDS = ("created", "source", "id", "heading", "message")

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
            _record("unreadable", path=path)
            _quarantine(path)
            continue
        outcome = "failed"
        try:
            # inside the try: a malformed field (e.g. a text "expires") must not stop the thread
            outcome = _skip_reason(payload, now)
            if outcome is None:
                _show(payload)
                outcome = "shown"
                notification_id = payload.get("id")
                if notification_id:
                    _seen_ids.add(notification_id)
        except Exception as exc:
            outcome = "failed"
            _log("failed to show %s: %s" % (path, exc), xbmc.LOGWARNING)
        finally:
            _record(outcome, payload)
            _remove(path)


def _read(path):
    try:
        with open(path, encoding="utf-8") as file:
            payload = json.load(file)
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _skip_reason(payload, now):
    """None to show the notification, else why not: expired or duplicate."""
    expires = payload.get("expires")
    if expires and now > expires:
        return "expired"
    notification_id = payload.get("id")
    if notification_id and notification_id in _seen_ids:
        return "duplicate"
    return None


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


def _history():
    """The history logger, set up on first use."""
    logger = logging.getLogger("osmc.notify.history")
    if not logger.handlers:
        os.makedirs(HISTORY_DIR, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            HISTORY_FILE,
            maxBytes=HISTORY_MAX_BYTES,
            backupCount=HISTORY_BACKUPS,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False  # not into Kodi's log or the root logger
    return logger


def _record(outcome, payload=None, path=""):
    """One history line per spool file handled. Never lets logging stop notifications."""
    try:
        entry = {"ts": datetime.now().isoformat(timespec="seconds"), "outcome": outcome}
        if payload:
            entry.update((key, payload[key]) for key in HISTORY_FIELDS if key in payload)
        else:
            entry["file"] = os.path.basename(path)
        _history().info(json.dumps(entry, ensure_ascii=False))
    except Exception as exc:
        _log("history: %s" % exc, xbmc.LOGWARNING)


def _log(message, level=None):
    if level is None:
        level = xbmc.LOGDEBUG
    xbmc.log("%s %s" % (_LOG_TAG, message), level)
