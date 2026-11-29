import json
import logging

import xbmc
import xbmcgui

from .protocol import DEFAULT_PORT, FCastServer
from .receiver import Receiver


class KodiLogHandler(logging.Handler):
    LEVELS = {logging.DEBUG: xbmc.LOGDEBUG, logging.INFO: xbmc.LOGINFO,
              logging.WARNING: xbmc.LOGWARNING, logging.ERROR: xbmc.LOGERROR}

    def emit(self, record):
        xbmc.log("[service.fcast.receiver] " + self.format(record),
                 self.LEVELS.get(record.levelno, xbmc.LOGINFO))


class Monitor(xbmc.Monitor):
    def __init__(self, receiver):
        super().__init__()
        self.receiver = receiver

    def onNotification(self, sender, method, data):
        if method == "Application.OnVolumeChanged":
            try:
                self.receiver.events.put(("volume", json.loads(data).get("volume")))
            except (ValueError, AttributeError):
                pass

    def onSettingsChanged(self):
        self.receiver.events.put(("settings",))


def run(addon):
    log = logging.getLogger("fcast")
    log.handlers[:] = [KodiLogHandler()]
    log.setLevel(logging.INFO)
    log.propagate = False

    receiver = Receiver(addon)
    monitor = Monitor(receiver)
    server = FCastServer(receiver, port=DEFAULT_PORT)
    receiver.server = server
    try:
        server.start()
    except OSError as exc:
        log.error("cannot listen on port %d: %s", DEFAULT_PORT, exc)
        xbmcgui.Dialog().notification("FCast", "Port %d is already in use" % DEFAULT_PORT,
                                      xbmcgui.NOTIFICATION_ERROR, 6000)
        return
    try:
        while not monitor.abortRequested():
            receiver.process_events()
            receiver.tick()
            if monitor.waitForAbort(0.25):
                break
    finally:
        server.stop()
        receiver.shutdown()
        log.info("FCast receiver stopped")
