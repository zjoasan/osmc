# -*- coding: utf-8 -*-
"""
    Transmission as a My OSMC plugin folder:
        ?module=osmctransmission                          Add torrent…, Speed, Alternative
                                                          speeds, All torrents, the torrents
        ?module=osmctransmission&torrent=<id>             a torrent: Pause/Resume, Remove…
        ?module=osmctransmission&action=<action>[&torrent=<id>]
              add, limits, alt, all, pause, resume, remove, delete, details,
              service_start, password, refresh

    Everything goes through osmc-actiond: the group "transmission" talks to Transmission's
    RPC (session id handshake, password, download folder check), the group "service" starts
    and stops transmission.service as a job (it waits 10 seconds before it starts), with a
    progress dialog whose Cancel leaves it starting in the background. The settings service
    keeps the folder current while it shows (watcher.py).

    SPDX-License-Identifier: GPL-2.0-or-later
"""

import xbmcaddon

from osmccommon import osmc_actions, osmc_ui
from osmccommon.osmc_folder import FolderPlugin
from osmccommon.osmc_ui import COLOUR_ERROR, COLOUR_MUTED, COLOUR_WARN, coloured, label

from . import texts

ADDON_ID = 'script.module.osmcsetting.transmission'
MODULE_ID = 'osmctransmission'
GROUP = 'transmission'
UNIT = 'transmission.service'
START_SECONDS = 15  # how long a start usually takes (the unit sleeps 10 s first)

# settings.xml key -> (set_speed key, kind, slider minimum, slider maximum)
SLIDERS = (
    ('down_limited', 'down_limited', bool, None, None),
    ('down_limit', 'down_limit', int, 100, 20000),
    ('up_limited', 'up_limited', bool, None, None),
    ('up_limit', 'up_limit', int, 10, 2000),
    ('alt_down', 'alt_down', int, 50, 5000),
    ('alt_up', 'alt_up', int, 10, 1000),
)


def slider_value(value, low, high):
    return max(low, min(high, int(value or 0)))


class TransmissionPlugin(FolderPlugin):
    ADDON_ID = ADDON_ID
    MODULE_ID = MODULE_ID
    ERROR_HEADING = 32000

    def run(self):
        params = self.params
        if 'action' in params:
            self.do_action(params['action'], params.get('torrent'))
        elif 'torrent' in params:
            self.torrent_menu(params['torrent'])
        else:
            self.list_root()

    # ---- the backend -----------------------------------------------------------------------

    def listing(self):
        return self.call(GROUP, 'list')

    def find(self, listing, torrent_id):
        return next(iter(t for t in (listing or {}).get('torrents', []) if str(t.get('id')) == str(torrent_id)),
                    None)

    def act(self, action, payload, busy=True):
        """A quick change: its result as a notification, then the folder redrawn."""
        reply = self.call(GROUP, action, payload, busy=busy)
        if reply is not None:
            osmc_ui.show_result(self.lang(32000), reply.get('message'), reply.get('warnings'))
            self.refresh()
        return reply

    def service(self, action, message):
        reply = osmc_actions.run_job(self.lang(32000), 'service', action, {'unit': UNIT},
                                     message=self.lang(message), expected=START_SECONDS)
        self.refresh()
        return reply

    # ---- the folder ----------------------------------------------------------------------

    def list_root(self):
        listing = self.listing()
        if listing is None:
            self.end_directory(None, self.lang(32000))
            return
        state = listing.get('state')
        if state == 'running':
            items = self.header_items(listing) + [self.torrent_item(t, listing['session'])
                                                  for t in sorted(listing.get('torrents', []),
                                                                  key=lambda t: t.get('name', '').casefold())]
        elif state == 'starting':
            items = [self.entry_item(label(self.lang(32039)), {'action': 'refresh'}, plot=self.lang(32074))]
        elif state == 'auth':
            items = [self.entry_item(label(self.lang(32040), self.lang(32041)), {'action': 'password'},
                                     plot=self.lang(32042))]
        elif state == 'forbidden':
            items = [self.entry_item(label(self.lang(32045)), {'action': 'refresh'},
                                     plot=coloured(listing.get('message', ''), COLOUR_ERROR))]
        elif state == 'missing':
            items = [self.entry_item(label(self.lang(32073)), {'action': 'refresh'},
                                     plot=listing.get('message', ''))]
        else:  # stopped or failed
            unit_state = listing.get('unit_state', '')
            details = [self.lang(32036)] + ([coloured(unit_state, COLOUR_ERROR)] if unit_state == 'failed' else [])
            items = [self.entry_item(label(self.lang(32035), *details), {'action': 'service_start'},
                                     plot=self.lang(32037))]
        self.end_directory(items, self.lang(32000))

    def header_items(self, listing):
        session = listing['session']
        base = session.get('speed_bytes') or 1000
        torrents = listing.get('torrents', [])
        no_limit = self.lang(32010)

        speed_now = ['↓ %s' % texts.speed(session.get('down_speed'), base),
                     '↑ %s' % texts.speed(session.get('up_speed'), base)]
        limits = '%s: ↓ %s  ↑ %s' % (self.lang(32011),
                                     texts.limit(session.get('down_limit'), session.get('down_limited'), no_limit),
                                     texts.limit(session.get('up_limit'), session.get('up_limited'), no_limit))
        problem = session.get('download_dir_problem')
        speed_plot = [self.lang(32012), '',
                      osmc_ui.row(self.lang(32049), texts.speed(session.get('down_speed'), base)),
                      osmc_ui.row(self.lang(32050), texts.speed(session.get('up_speed'), base)),
                      osmc_ui.row(self.lang(32011), limits.split(': ', 1)[1]),
                      osmc_ui.row(self.lang(32013), session.get('download_dir')),
                      osmc_ui.row(self.lang(32014), texts.size(session['free_space'])
                                  if session.get('free_space') is not None else '')]
        if problem:
            speed_plot.append(osmc_ui.row(self.lang(32066), coloured(problem, COLOUR_ERROR)))
        speed_plot.append(osmc_ui.row(self.lang(32015), session.get('version')))
        speed_details = speed_now + ([coloured(self.lang(32066), COLOUR_WARN)] if problem else [])

        alt_on = session.get('alt_enabled')
        alt_plot = self.lang(32065) % (texts.limit(session.get('alt_down'), True, no_limit),
                                       texts.limit(session.get('alt_up'), True, no_limit))

        counts = []
        for state, string_id in texts.COUNTED:
            number = len([t for t in torrents if t.get('state') == state])
            if number:
                text = self.lang(string_id) % number
                counts.append(coloured(text, COLOUR_ERROR) if state == 'error' else text)

        return [
            self.entry_item(self.lang(32002), {'action': 'add'}, plot=self.lang(32003)),
            self.entry_item(label(self.lang(32005), *speed_details), {'action': 'limits'}, second=limits,
                            plot='[CR]'.join(speed_plot)),
            self.entry_item(label(self.lang(32006), self.lang(32008) if alt_on else self.lang(32009)),
                            {'action': 'alt'}, plot=alt_plot, selected=bool(alt_on)),
            self.entry_item(label(self.lang(32007), *(counts or [self.lang(32021)])), {'action': 'all'},
                            plot=self.lang(32069)),
        ]

    def state_text(self, torrent, colour=False):
        text = self.lang(texts.STATES.get(torrent.get('state'), texts.UNKNOWN_STATE))
        if colour and torrent.get('state') == 'error':
            return coloured(text, COLOUR_ERROR)
        if colour and torrent.get('state') in ('paused', 'finished'):
            return coloured(text, COLOUR_MUTED)
        return text

    def torrent_item(self, torrent, session):
        base = session.get('speed_bytes') or 1000
        state = torrent.get('state')
        active = state in texts.ACTIVE_STATES
        eta = texts.duration(torrent.get('eta'))
        ratio = texts.ratio(torrent.get('ratio'))

        second = []
        if active:
            second.append('↓ %s  ↑ %s' % (texts.speed(torrent.get('down'), base), texts.speed(torrent.get('up'), base)))
        if eta and state == 'downloading':
            second.append(self.lang(32067) % eta)
        if ratio is not None:
            second.append(self.lang(32068) % ratio)

        rows = [osmc_ui.row(self.lang(32046), self.state_text(torrent, colour=True)),
                osmc_ui.row(self.lang(32047), '%s  (%s)' % (texts.percent(torrent.get('percent')),
                                                             self.lang(32048) % (texts.size(torrent.get('done')),
                                                                                 texts.size(torrent.get('size'))))),
                osmc_ui.row(self.lang(32049), texts.speed(torrent.get('down'), base)),
                osmc_ui.row(self.lang(32050), texts.speed(torrent.get('up'), base)),
                osmc_ui.row(self.lang(32051), eta or ''),
                osmc_ui.row(self.lang(32052), ratio or ''),
                osmc_ui.row(self.lang(32070), texts.size(torrent.get('uploaded'))),
                osmc_ui.row(self.lang(32053), self.lang(32054) % (torrent.get('peers', 0), torrent.get('sending', 0),
                                                                   torrent.get('receiving', 0))),
                osmc_ui.row(self.lang(32013), torrent.get('dir'))]
        if torrent.get('error'):
            rows.insert(1, osmc_ui.row(self.lang(32055), coloured(torrent['error'], COLOUR_ERROR)))

        torrent_id = torrent.get('id')
        return self.entry_item(
            label(torrent.get('name', ''), texts.percent(torrent.get('percent')),
                  self.state_text(torrent, colour=True)),
            {'torrent': torrent_id}, second='  ·  '.join(second), plot='[CR][CR]'.join(rows), selected=active,
            context=self.context_menu(self.torrent_actions(torrent), torrent=torrent_id),
            properties={'percent': int(torrent.get('percent') or 0), 'state': state or '',
                        'down': texts.speed(torrent.get('down'), base), 'up': texts.speed(torrent.get('up'), base),
                        'eta': eta or '', 'ratio': ratio or ''})

    def torrent_actions(self, torrent):
        paused = torrent.get('state') in ('paused', 'finished', 'error')
        return [(self.lang(32027) if paused else self.lang(32026), 'resume' if paused else 'pause'),
                (self.lang(32028), 'remove'), (self.lang(32029), 'delete'), (self.lang(32030), 'details')]

    def torrent_menu(self, torrent_id):
        listing = self.listing()
        torrent = self.find(listing, torrent_id)
        if torrent is None:
            self.refresh()
            return
        choice = self.choose(torrent.get('name', ''), self.torrent_actions(torrent))
        if choice:
            self.torrent_action(choice, torrent, listing)

    # ---- actions -------------------------------------------------------------------------

    def do_action(self, action, torrent_id=None):
        if action == 'refresh':
            self.refresh()
        elif action == 'add':
            self.add()
        elif action == 'limits':
            self.speed_limits()
        elif action == 'alt':
            listing = self.listing()
            if listing and listing.get('session'):
                self.act('alt_speed', {'enabled': not listing['session'].get('alt_enabled')})
        elif action == 'all':
            self.all_menu()
        elif action == 'service_start':
            self.service('start', 32038)
        elif action == 'password':
            self.password()
        elif torrent_id is not None:
            listing = self.listing()
            torrent = self.find(listing, torrent_id)
            if torrent is None:
                self.refresh()
                return
            self.torrent_action(action, torrent, listing)

    def torrent_action(self, action, torrent, listing):
        name = torrent.get('name', '')
        ids = [torrent['id']]
        if action == 'pause':
            self.act('stop', {'ids': ids})
        elif action == 'resume':
            self.act('start', {'ids': ids})
        elif action == 'remove':
            if osmc_ui.confirm(self.lang(32034), self.lang(32031) % name, yeslabel=self.lang(32034)):
                self.act('remove', {'ids': ids, 'delete_data': False})
        elif action == 'delete':
            if osmc_ui.confirm(self.lang(32034), self.lang(32031) % name, yeslabel=self.lang(32034),
                               twice=self.lang(32032) % name):
                self.act('remove', {'ids': ids, 'delete_data': True})
        elif action == 'details':
            self.dialog.textviewer(name, self.torrent_item(torrent, listing.get('session') or {})[1].plot)

    def all_menu(self):
        choice = self.choose(self.lang(32007), [(self.lang(32022), 'start'), (self.lang(32023), 'stop'),
                                                (self.lang(32025), 'restart'), (self.lang(32024), 'service_stop')])
        if choice in ('start', 'stop'):
            self.act(choice, {'all': True})
        elif choice == 'restart':
            self.service('restart', 32072)
        elif choice == 'service_stop':
            self.service('stop', 32071)

    def add(self):
        url = osmc_ui.keyboard(self.lang(32004))
        if not url:
            return
        if not url.lower().startswith(('magnet:', 'http://', 'https://')):
            self.dialog.ok(self.lang(32002), self.lang(32064))
            return
        self.act('add', {'url': url})

    def password(self):
        listing = self.listing() or {}
        username = osmc_ui.keyboard(self.lang(32043), listing.get('username') or 'osmc')
        if username is None:
            return
        password = osmc_ui.keyboard(self.lang(32044), hidden=True)
        if not password:
            return
        self.act('set_credentials', {'username': username, 'password': password})

    def speed_limits(self):
        """The daemon's limits into settings.xml, Kodi's settings dialog with its sliders, and
        what was changed there back to the daemon."""
        listing = self.listing()
        session = (listing or {}).get('session')
        if not session:
            self.refresh()
            return
        written = {}
        for setting, key, kind, low, high in SLIDERS:
            if kind is bool:
                written[setting] = bool(session.get(key))
                self.addon.setSettingBool(setting, written[setting])
            else:
                written[setting] = slider_value(session.get(key), low, high)
                self.addon.setSettingInt(setting, written[setting])
        self.addon.openSettings()  # modal: returns when the dialog closes
        fresh = xbmcaddon.Addon(ADDON_ID)
        changes = {}
        for setting, key, kind, low, high in SLIDERS:
            value = fresh.getSettingBool(setting) if kind is bool else fresh.getSettingInt(setting)
            if value != written[setting]:
                changes[key] = value
        if changes:
            self.act('set_speed', changes)


def run(handle, params):
    TransmissionPlugin.entry(handle, params)
