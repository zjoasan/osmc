# -*- coding: utf-8 -*-
"""
    FCast as a My OSMC plugin folder:
        ?module=osmcfcast                    FCast receiver (on/off), Receiver settings…
        ?module=osmcfcast&action=toggle      turn it on or off
        ?module=osmcfcast&action=settings    the receiver's own settings dialog

    On and off go through osmc-actiond (group "fcast"): the service add-on is enabled or
    disabled with osmc-addon-ctl, and the mDNS announcement published or withdrawn, so
    phones only see this device while it can receive. The settings service keeps the
    folder current while it shows (watcher.py).

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import socket

import xbmcaddon

from osmccommon import osmc_ui
from osmccommon.osmc_folder import FolderPlugin
from osmccommon.osmc_ui import COLOUR_ERROR, COLOUR_OK, COLOUR_WARN, coloured, label

GROUP = 'fcast'
RECEIVER_ID = 'service.fcast.receiver'


def device_name():
    """The name phones show: the receiver's setting, or the host name like the receiver."""
    try:
        name = xbmcaddon.Addon(RECEIVER_ID).getSettingString('device_name').strip()
    except Exception:  # disabled add-ons may not be reachable from Python
        name = ''
    return name or socket.gethostname()


class FCastPlugin(FolderPlugin):
    ADDON_ID = 'script.module.osmcsetting.fcast'
    MODULE_ID = 'osmcfcast'
    ERROR_HEADING = 32000

    def run(self):
        action = self.params.get('action')
        if action == 'toggle':
            self.toggle()
        elif action == 'settings':
            self.receiver_settings()
        else:
            self.list_root()

    def yes_no(self, value):
        return self.lang(32014 if value else 32015)

    def list_root(self):
        state = self.call(GROUP, 'status')
        if state is None:
            self.end_directory(None, self.lang(32000))
            return
        on = state.get('enabled')
        if state.get('queued'):
            detail = coloured(self.lang(32006), COLOUR_WARN)
        elif on and not state.get('listening'):
            detail = coloured(self.lang(32005), COLOUR_WARN)
        else:
            detail = ''
        rows = [osmc_ui.row(self.lang(32009), coloured(self.lang(32003), COLOUR_OK) if on else self.lang(32004)),
                osmc_ui.row(self.lang(32010), self.yes_no(state.get('listening'))),
                osmc_ui.row(self.lang(32011), self.yes_no(state.get('published'))),
                osmc_ui.row(self.lang(32012), device_name()),
                osmc_ui.row(self.lang(32013), state.get('port'))]
        notes = [self.lang(32016 if on else 32017)]
        if on and not state.get('listening') and not state.get('queued'):
            notes.append(coloured(self.lang(32018), COLOUR_WARN))
        if not state.get('avahi'):
            notes.append(coloured(self.lang(32019), COLOUR_ERROR))
        items = [self.entry_item(label(self.lang(32002), self.lang(32003) if on else self.lang(32004), detail),
                                 {'action': 'toggle'}, selected=bool(on),
                                 plot='[CR][CR]'.join(notes + rows),
                                 properties={'enabled': 'true' if on else 'false'})]
        if on:
            items.append(self.entry_item(self.lang(32007), {'action': 'settings'}, plot=self.lang(32008)))
        self.end_directory(items, self.lang(32000))

    def toggle(self):
        state = self.call(GROUP, 'status')
        if state is None:
            return
        turn_on = not state.get('enabled')
        reply = self.call(GROUP, 'enable' if turn_on else 'disable', busy=True)
        if reply is not None:
            osmc_ui.notify(self.lang(32000), reply.get('message'))
        self.refresh()

    def receiver_settings(self):
        try:
            xbmcaddon.Addon(RECEIVER_ID).openSettings()
        except Exception as error:  # turned off meanwhile
            osmc_ui.show_error(self.lang(32000), error)
        self.refresh()


def run(handle, params):
    FCastPlugin.entry(handle, params)
