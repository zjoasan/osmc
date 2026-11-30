# -*- coding: utf-8 -*-
"""
    Fake xbmc, xbmcgui, xbmcplugin, xbmcaddon and xbmcvfs, enough to test My OSMC modules
    (folders, dialogs, editors, watchers) without Kodi. App packages use it as well:

        sys.path.insert(0, '<repo>/package/mediacenter-addon-osmc/tests')
        import kodistubs
        kodi = kodistubs.install()
        kodi.addon('script.module.osmccommon', '<path to the add-on>')   # strings, name, path
        kodi.answer('select', 2)          # the next Dialog().select() returns 2
        kodi.answer('keyboard', 'text')   # the next keyboard is confirmed with 'text'
        ... run the code ...
        kodi.calls('ok')                  # [(heading, text), ...] shown so far
        kodi.directory                    # the items of the folder that was ended
        kodi.reset()

    A dialog without a queued answer gets the "cancelled" answer (-1, False, None).
"""

import os
import re
import sys
import time
import types
from collections import defaultdict, deque


class Kodi(object):

    def __init__(self):
        self.addons = {}
        self.reset()

    def reset(self):
        self.answers = defaultdict(deque)
        self.log = []                  # (kind, args)
        self.builtins = []
        self.info_labels = {}
        self.conditions = {}
        self.windows = defaultdict(dict)
        self.settings = defaultdict(dict)
        self.directory = None          # {'items': [...], 'succeeded': bool, 'category': ...}
        self.progress = []             # (percent, text) updates of DialogProgress
        self.cancel_progress_after = None
        self.open_settings = None      # callable(addon_id) run by Addon.openSettings()
        self.abort = False
        self.messages = []             # xbmc.log lines

    # ---- scripting -----------------------------------------------------------------------

    def answer(self, kind, *values):
        self.answers[kind].extend(values)

    def take(self, kind, default):
        queue = self.answers[kind]
        value = queue.popleft() if queue else default
        return value(*self.log[-1][1]) if callable(value) else value

    def record(self, kind, *args):
        self.log.append((kind, args))

    def calls(self, kind):
        return [args for k, args in self.log if k == kind]

    def addon(self, addon_id, path, name=None):
        self.addons[addon_id] = {'path': path, 'name': name or addon_id, 'strings': read_strings(path)}


def read_strings(path):
    strings = {}
    po = os.path.join(path, 'resources', 'language', 'resource.language.en_gb', 'strings.po')
    try:
        with open(po, encoding='utf-8') as handle:
            text = handle.read()
    except OSError:
        return strings
    for match in re.finditer(r'msgctxt "#(\d+)"\s*\nmsgid "((?:[^"\\]|\\.)*)"', text):
        strings[int(match.group(1))] = match.group(2).replace('\\"', '"')
    return strings


KODI = Kodi()


def _module(name):
    module = types.ModuleType(name)
    sys.modules[name] = module
    return module


def install():
    """Puts the fake modules in sys.modules; returns the controller."""
    # ---- xbmc
    xbmc = _module('xbmc')
    xbmc.LOGDEBUG, xbmc.LOGINFO, xbmc.LOGWARNING, xbmc.LOGERROR = 0, 1, 2, 3
    xbmc.log = lambda msg, level=0: KODI.messages.append((level, msg))
    xbmc.executebuiltin = lambda command, wait=False: KODI.builtins.append(command)
    xbmc.getInfoLabel = lambda name: KODI.info_labels.get(name, '')
    xbmc.getCondVisibility = lambda name: bool(KODI.conditions.get(name, False))
    xbmc.executeJSONRPC = lambda request: '{"result": {}}'
    xbmc.getLocalizedString = lambda string_id: 'kodi#%d' % string_id

    class Keyboard(object):
        def __init__(self, default='', heading='', hidden=False):
            self.default, self.heading, self.hidden = default, heading, hidden
            self.text, self.confirmed = default, False

        def doModal(self):
            KODI.record('keyboard', self.heading, self.default, self.hidden)
            value = KODI.take('keyboard', None)
            self.confirmed = value is not None
            self.text = value if value is not None else self.default

        def isConfirmed(self):
            return self.confirmed

        def getText(self):
            return self.text

    class Monitor(object):
        def waitForAbort(self, seconds=0):
            time.sleep(min(seconds or 0, 0.02))
            return KODI.abort

        def abortRequested(self):
            return KODI.abort

    xbmc.Keyboard, xbmc.Monitor = Keyboard, Monitor

    # ---- xbmcgui
    xbmcgui = _module('xbmcgui')
    xbmcgui.NOTIFICATION_INFO, xbmcgui.NOTIFICATION_WARNING, xbmcgui.NOTIFICATION_ERROR = 'info', 'warning', 'error'
    xbmcgui.DLG_YESNO_NO_BTN, xbmcgui.DLG_YESNO_YES_BTN, xbmcgui.DLG_YESNO_CUSTOM_BTN = 10, 11, 12
    xbmcgui.INPUT_ALPHANUM, xbmcgui.INPUT_NUMERIC = 0, 1

    class Window(object):
        def __init__(self, window_id=10000):
            self.props = KODI.windows[window_id]

        def getProperty(self, key):
            return self.props.get(key, '')

        def setProperty(self, key, value):
            self.props[key] = value

        def clearProperty(self, key):
            self.props.pop(key, None)

    class Dialog(object):
        def ok(self, heading, message):
            KODI.record('ok', heading, message)
            return True

        def yesno(self, heading, message, nolabel='', yeslabel='', autoclose=0, defaultbutton=None):
            KODI.record('yesno', heading, message)
            return bool(KODI.take('yesno', False))

        def yesnocustom(self, heading, message, customlabel='', nolabel='', yeslabel='', autoclose=0,
                        defaultbutton=None):
            KODI.record('yesnocustom', heading, message)
            return KODI.take('yesnocustom', -1)

        def select(self, heading, items, autoclose=0, preselect=-1, useDetails=False):
            labels = [item.getLabel() if isinstance(item, ListItem) else item for item in items]
            KODI.record('select', heading, labels)
            return KODI.take('select', -1)

        def notification(self, heading, message, icon='', time=5000, sound=True):
            KODI.record('notification', heading, message)

        def textviewer(self, heading, text, usemono=False):
            KODI.record('textviewer', heading, text)

        def browse(self, kind, heading, shares, mask='', useThumbs=False, treatAsFolder=False, defaultt=''):
            KODI.record('browse', heading, defaultt)
            return KODI.take('browse', defaultt)

        def numeric(self, kind, heading, defaultt=''):
            KODI.record('numeric', heading, defaultt)
            return KODI.take('numeric', defaultt)

        def input(self, heading, defaultt='', type=0, option=0, autoclose=0):
            KODI.record('input', heading, defaultt)
            return KODI.take('input', '')

    class DialogProgress(object):
        def create(self, heading, message=''):
            KODI.record('progress', heading, message)
            self.updates = 0

        def update(self, percent, message=''):
            KODI.progress.append((percent, message))
            self.updates += 1

        def iscanceled(self):
            after = KODI.cancel_progress_after
            return after is not None and self.updates >= after

        def close(self):
            KODI.record('progress_close')

    class _Tag(object):
        def __init__(self, item):
            self.item = item

        def setPlot(self, plot):
            self.item.plot = plot

    class ListItem(object):
        def __init__(self, label='', label2='', path='', offscreen=False):
            self.label, self.label2, self.path = label, label2, path
            self.art, self.props, self.context, self.selected, self.plot = {}, {}, [], False, ''

        def getLabel(self):
            return self.label

        def getLabel2(self):
            return self.label2

        def setArt(self, art):
            self.art.update(art)

        def setProperty(self, key, value):
            self.props[key] = value

        def getProperty(self, key):
            return self.props.get(key, '')

        def select(self, selected):
            self.selected = selected

        def addContextMenuItems(self, items, replaceItems=False):
            self.context.extend(items)

        def getVideoInfoTag(self):
            return _Tag(self)

    xbmcgui.Window, xbmcgui.Dialog, xbmcgui.DialogProgress, xbmcgui.ListItem = Window, Dialog, DialogProgress, ListItem

    # ---- xbmcplugin
    xbmcplugin = _module('xbmcplugin')

    def set_category(handle, category):
        KODI.directory = dict(KODI.directory or {}, category=category)

    def add_items(handle, items, total=0):
        KODI.directory = dict(KODI.directory or {}, items=list(items))

    def end(handle, succeeded=True, updateListing=False, cacheToDisc=True):
        KODI.directory = dict(KODI.directory or {}, succeeded=succeeded)

    xbmcplugin.setPluginCategory, xbmcplugin.addDirectoryItems, xbmcplugin.endOfDirectory = set_category, add_items, end

    # ---- xbmcaddon
    xbmcaddon = _module('xbmcaddon')

    class Addon(object):
        def __init__(self, addon_id=None):
            self.id = addon_id
            self.info = KODI.addons.get(addon_id, {'path': '', 'name': addon_id, 'strings': {}})

        def getLocalizedString(self, string_id):
            return self.info['strings'].get(string_id, '')

        def getAddonInfo(self, key):
            return {'id': self.id, 'name': self.info['name'], 'path': self.info['path'],
                    'version': '0'}.get(key, '')

        def getSetting(self, key):
            return str(KODI.settings[self.id].get(key, ''))

        def getSettingString(self, key):
            return str(KODI.settings[self.id].get(key, ''))

        def getSettingBool(self, key):
            return bool(KODI.settings[self.id].get(key, False))

        def getSettingInt(self, key):
            return int(KODI.settings[self.id].get(key, 0))

        def setSetting(self, key, value):
            KODI.settings[self.id][key] = value

        def setSettingString(self, key, value):
            KODI.settings[self.id][key] = str(value)

        def setSettingBool(self, key, value):
            KODI.settings[self.id][key] = bool(value)

        def setSettingInt(self, key, value):
            KODI.settings[self.id][key] = int(value)

        def openSettings(self):
            KODI.record('open_settings', self.id)
            if KODI.open_settings:
                KODI.open_settings(self.id)

    xbmcaddon.Addon = Addon

    # ---- xbmcvfs
    xbmcvfs = _module('xbmcvfs')
    xbmcvfs.translatePath = lambda path: path
    xbmcvfs.exists = os.path.exists

    class File(object):
        """xbmcvfs.File on local paths (Kodi's own paths, smb:// and the like are not faked)."""

        def __init__(self, path, mode='r'):
            self.handle = open(path, 'wb' if mode == 'w' else 'rb')

        def readBytes(self, count=-1):
            return bytearray(self.handle.read(count if count and count > 0 else -1))

        def read(self, count=-1):
            return self.readBytes(count).decode('utf-8', 'replace')

        def write(self, data):
            self.handle.write(data if isinstance(data, (bytes, bytearray)) else data.encode('utf-8'))
            return True

        def close(self):
            self.handle.close()

    xbmcvfs.File = File

    return KODI
