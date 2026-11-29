"""Maps FCast commands onto Kodi's player and picture viewer.

Network threads only enqueue work; every Kodi call happens on the service's
main thread in process_events()/tick(), so playback logic is serialized.
"""
import json
import logging
import os
import queue
import socket
import threading
import time
from urllib.parse import quote, unquote, urlparse
from urllib.request import Request, urlopen

import xbmc
import xbmcgui
import xbmcvfs

from .protocol import EventType, Handler, Op, PlaybackState, now_ms

log = logging.getLogger("fcast")

APP_NAME = "FCast for OSMC"
DEFAULT_SLIDE_SECONDS = 5.0
START_TIMEOUT = 30.0
ALLOWED_SCHEMES = ("http", "https")   # never let a LAN sender open local files
ADAPTIVE_MIMES = {
    "application/dash+xml": "mpd",
    "application/x-mpegurl": "m3u8",
    "application/vnd.apple.mpegurl": "m3u8",
}


def jsonrpc(method, params=None):
    req = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        req["params"] = params
    try:
        return json.loads(xbmc.executeJSONRPC(json.dumps(req))).get("result")
    except Exception as exc:
        log.warning("JSON-RPC %s failed: %s", method, exc)
        return None


def media_kind(mime):
    mime = (mime or "").lower()
    if mime.startswith("image/"):
        return "image"
    if mime.startswith("audio/"):
        return "audio"
    return "video"


def with_headers(url, headers):
    if not headers:
        return url
    return url + "|" + "&".join("%s=%s" % (quote(str(k)), quote(str(v))) for k, v in headers.items())


class KodiPlayer(xbmc.Player):
    def __init__(self, events):
        super().__init__()
        self._events = events

    def onAVStarted(self):
        self._events.put(("player", "started"))

    def onPlayBackEnded(self):
        self._events.put(("player", "ended"))

    def onPlayBackStopped(self):
        self._events.put(("player", "stopped"))

    def onPlayBackError(self):
        self._events.put(("player", "error"))

    def onPlayBackPaused(self):
        self._events.put(("player", "paused"))

    def onPlayBackResumed(self):
        self._events.put(("player", "resumed"))

    def onPlayBackSeek(self, time_ms, offset_ms):
        self._events.put(("player", "seek"))


class Receiver(Handler):
    def __init__(self, addon):
        self.addon = addon
        self.server = None
        self.events = queue.Queue()
        self.player = KodiPlayer(self.events)
        self.profile = xbmcvfs.translatePath(addon.getAddonInfo("profile"))
        self.version = addon.getAddonInfo("version")
        self.settings = {}
        self.load_settings()

        self.items = []
        self.index = 0
        self.kind = None             # None | "av" | "image"
        self.owned = False           # Kodi is currently showing what a sender cast
        self.pending_start = False
        self.pending_since = 0.0
        self.pending_seek = None
        self.expect_stop = False     # we stopped the player ourselves
        self.image_started = 0.0
        self.image_duration = None
        self.image_paused_at = None
        self._last_update = 0.0
        self._last_state = None
        self._snapshot_lock = threading.Lock()
        self._play_snapshot = None

    # ------------------------------------------------------------ settings
    def load_settings(self):
        a = self.addon
        try:
            self.settings = {
                "notify": a.getSettingBool("notify_connect"),
                "stop_on_disconnect": a.getSettingBool("stop_on_disconnect"),
                "name": a.getSettingString("device_name").strip(),
            }
        except Exception:
            self.settings = {"notify": True, "stop_on_disconnect": False, "name": ""}

    def display_name(self):
        return self.settings.get("name") or socket.gethostname()

    def notify(self, text, error=False):
        icon = xbmcgui.NOTIFICATION_ERROR if error else xbmcgui.NOTIFICATION_INFO
        xbmcgui.Dialog().notification("FCast", text, icon, 4000, False)

    # ------------------------------------------- called from network threads
    def initial_message(self):
        with self._snapshot_lock:
            play_data = self._play_snapshot
        return {"displayName": self.display_name(), "appName": APP_NAME,
                "appVersion": self.version, "playData": play_data}

    def on_connect(self, session):
        self.events.put(("connect", session))

    def on_disconnect(self, session):
        self.events.put(("disconnect", session))

    def on_command(self, session, op, body):
        self.events.put(("cmd", session, op, body))

    # ------------------------------------------------- main thread: events
    def process_events(self):
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                return
            try:
                self._handle(event)
            except Exception as exc:
                log.exception("error handling %s", event[0])
                self.error("Receiver error: %s" % exc)

    def _handle(self, event):
        kind = event[0]
        if kind == "cmd":
            self._command(*event[1:])
        elif kind == "player":
            self._player_event(event[1])
        elif kind == "connect":
            if self.settings.get("notify"):
                self.notify("Sender connected: %s" % event[1].addr[0])
        elif kind == "disconnect":
            if (self.settings.get("stop_on_disconnect") and self.server
                    and not self.server.sessions() and (self.owned or self.pending_start)):
                self.stop()
        elif kind == "volume":
            if event[1] is not None and self.server:
                self.server.broadcast(Op.VOLUME_UPDATE, {"generationTime": now_ms(),
                                                         "volume": max(0.0, min(1.0, float(event[1]) / 100.0))})
        elif kind == "settings":
            self.load_settings()

    def _command(self, session, op, body):
        if op == Op.PLAY:
            self.play(body)
        elif op == Op.PAUSE:
            self.pause()
        elif op == Op.RESUME:
            self.resume()
        elif op == Op.STOP:
            self.stop()
        elif op == Op.SEEK:
            self.seek(body.get("time"))
        elif op == Op.SET_VOLUME:
            self.set_volume(body.get("volume"))
        elif op == Op.SET_SPEED:
            self.set_speed(body.get("speed"))
        elif op == Op.SET_PLAYLIST_ITEM:
            self.set_item(body.get("itemIndex"))
        else:
            log.info("ignoring opcode %d from %s", op, session.addr[0])
            return
        self.send_update(force=True)

    def _player_event(self, ev):
        if ev == "started":
            if self.pending_start:
                self.pending_start = False
                self.owned = True
                if self.pending_seek:
                    self.player.seekTime(self.pending_seek)
                    self.pending_seek = None
                self._emit(EventType.MEDIA_ITEM_START)
            elif self.owned or self.kind:
                # Something else (the remote, another app) took over the player.
                log.info("playback taken over locally; releasing cast")
                self._release(stop_player=False)
        elif ev == "ended":
            if not self.pending_start and self.owned and self.kind == "av":
                self._emit(EventType.MEDIA_ITEM_END)
                self._advance()
        elif ev == "stopped":
            if self.pending_start:
                pass
            elif self.expect_stop:
                self.expect_stop = False
            elif self.owned and self.kind == "av":
                self._emit(EventType.MEDIA_ITEM_END)
                self._release(stop_player=False)
        elif ev == "error":
            if self.pending_start or (self.owned and self.kind == "av"):
                self.error("Kodi could not play the cast media")
                self._release(stop_player=False)
        self.send_update(force=True)

    # ------------------------------------------------- main thread: commands
    def play(self, msg):
        container = (msg.get("container") or "").lower()
        if container == "application/json":
            playlist = self._load_json(msg)
            if not isinstance(playlist, dict) or playlist.get("contentType", 0) != 0:
                return self.error("Unsupported JSON content")
            items = [i for i in (playlist.get("items") or []) if isinstance(i, dict)]
            if not items:
                return self.error("Playlist is empty")
            offset = int(playlist.get("offset") or 0)
            volume = playlist.get("volume", msg.get("volume"))
        else:
            items, offset, volume = [msg], 0, msg.get("volume")

        self.items = items
        with self._snapshot_lock:
            self._play_snapshot = msg
        if volume is not None:
            self.set_volume(volume)
        if self.server:
            self.server.broadcast(Op.PLAY_UPDATE, {"generationTime": now_ms(), "playData": msg})
        self._start_item(max(0, min(offset, len(items) - 1)))

    def pause(self):
        if self.kind == "av" and self.owned and not xbmc.getCondVisibility("Player.Paused"):
            self.player.pause()
        elif self.kind == "image" and self.image_paused_at is None:
            self.image_paused_at = time.time()

    def resume(self):
        if self.kind == "av" and self.owned and xbmc.getCondVisibility("Player.Paused"):
            self.player.pause()
        elif self.kind == "image" and self.image_paused_at is not None:
            self.image_started += time.time() - self.image_paused_at
            self.image_paused_at = None

    def stop(self):
        if self.owned or self.pending_start:
            self._emit(EventType.MEDIA_ITEM_END)
        self._release(stop_player=True)

    def seek(self, seconds):
        if self.kind == "av" and self.owned and seconds is not None:
            self.player.seekTime(float(seconds))

    def set_volume(self, volume):
        if volume is None:
            return
        jsonrpc("Application.SetVolume", {"volume": int(round(max(0.0, min(1.0, float(volume))) * 100))})

    def set_speed(self, speed):
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            return
        if abs(speed - 1.0) > 0.01:
            log.info("playback speed %.2f requested; Kodi only plays at 1.0 here", speed)

    def set_item(self, index):
        try:
            index = int(index)
        except (TypeError, ValueError):
            return
        if 0 <= index < len(self.items):
            self._start_item(index)

    # ------------------------------------------------------------ internals
    def _start_item(self, index):
        self.index = index
        item = self.items[index]
        kind = media_kind(item.get("container"))
        self._emit(EventType.MEDIA_ITEM_CHANGE)
        try:
            if kind == "image":
                self._show_image(item)
            else:
                self._play_av(item, kind)
        except ValueError as exc:
            self.error(str(exc))
            self._release(stop_player=True)

    def _check_url(self, url):
        if not url:
            raise ValueError("Cast item has no URL")
        if urlparse(url).scheme.lower() not in ALLOWED_SCHEMES:
            raise ValueError("Refusing non-HTTP URL")
        return url

    def _show_image(self, item):
        url = with_headers(self._check_url(item.get("url")), item.get("headers"))
        if self.kind == "av" and self.player.isPlaying():
            self.expect_stop = True
            self.player.stop()
        xbmc.executebuiltin('ShowPicture("%s")' % url.replace('"', '\\"'))
        self.kind = "image"
        self.owned = True
        self.pending_start = False
        self.image_started = time.time()
        self.image_paused_at = None
        duration = item.get("showDuration")
        self.image_duration = float(duration) if duration else (
            DEFAULT_SLIDE_SECONDS if len(self.items) > 1 else None)
        self._emit(EventType.MEDIA_ITEM_START)

    def _play_av(self, item, kind):
        mime = (item.get("container") or "").lower()
        headers = item.get("headers") or {}
        url = item.get("url")
        if url:
            path = self._check_url(url)
        elif item.get("content") and mime in ADAPTIVE_MIMES:
            path = self._write_manifest(item["content"], ADAPTIVE_MIMES[mime])
        else:
            raise ValueError("Cast item has neither URL nor playable content")

        use_ia = mime in ADAPTIVE_MIMES and xbmc.getCondVisibility("System.HasAddon(inputstream.adaptive)")
        if not use_ia:
            path = with_headers(path, headers)
        li = xbmcgui.ListItem(path=path, offscreen=True)
        if mime:
            li.setMimeType(mime)
        li.setContentLookup(False)   # no extra HEAD/probe requests against the phone
        if use_ia:
            li.setProperty("inputstream", "inputstream.adaptive")
            if headers:
                hdr = "&".join("%s=%s" % (quote(str(k)), quote(str(v))) for k, v in headers.items())
                li.setProperty("inputstream.adaptive.manifest_headers", hdr)
                li.setProperty("inputstream.adaptive.stream_headers", hdr)

        meta = item.get("metadata") or {}
        title = meta.get("title") or unquote(os.path.basename(urlparse(url or "").path)) or "FCast"
        try:
            tag = li.getMusicInfoTag() if kind == "audio" else li.getVideoInfoTag()
            tag.setTitle(title)
        except Exception:
            pass
        if meta.get("thumbnailUrl"):
            li.setArt({"thumb": meta["thumbnailUrl"], "icon": meta["thumbnailUrl"]})

        self._close_slideshow()
        self.kind = "av"
        self.owned = False
        self.pending_start = True
        self.pending_since = time.time()
        self.pending_seek = float(item["time"]) if item.get("time") else None
        self.player.play(path, li)

    def _write_manifest(self, content, ext):
        os.makedirs(self.profile, exist_ok=True)
        path = os.path.join(self.profile, "cast-manifest." + ext)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        return path

    def _load_json(self, msg):
        if msg.get("content"):
            try:
                return json.loads(msg["content"])
            except ValueError:
                return None
        url = msg.get("url")
        if not url:
            return None
        try:
            self._check_url(url)
            req = Request(url, headers=msg.get("headers") or {})
            with urlopen(req, timeout=10) as resp:
                return json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))
        except Exception as exc:
            log.warning("could not load playlist %s: %s", url, exc)
            return None

    def _advance(self):
        if self.index + 1 < len(self.items):
            self._start_item(self.index + 1)
        else:
            self._release(stop_player=True)

    def _close_slideshow(self):
        if xbmc.getCondVisibility("Window.IsActive(slideshow)"):
            xbmc.executebuiltin("Action(Back)")

    def _release(self, stop_player):
        if stop_player:
            if self.kind == "av" and (self.owned or self.pending_start) and self.player.isPlaying():
                self.expect_stop = True
                self.player.stop()
            if self.kind == "image":
                self._close_slideshow()
        self.kind = None
        self.owned = False
        self.pending_start = False
        self.pending_seek = None
        with self._snapshot_lock:
            self._play_snapshot = None
        self.send_update(force=True)

    def _emit(self, etype):
        if self.server and self.items and 0 <= self.index < len(self.items):
            self.server.broadcast_event({"type": etype, "item": self.items[self.index]})

    def error(self, message):
        log.warning("playback error: %s", message)
        if self.server:
            self.server.broadcast(Op.PLAYBACK_ERROR, {"message": message})
        self.notify(message, error=True)

    # ------------------------------------------------------ periodic work
    def tick(self):
        now = time.time()
        if self.pending_start and now - self.pending_since > START_TIMEOUT:
            self.error("Timed out waiting for playback to start")
            self._release(stop_player=True)
        elif self.kind == "image" and self.owned:
            if now - self.image_started > 2 and not xbmc.getCondVisibility("Window.IsActive(slideshow)"):
                self._emit(EventType.MEDIA_ITEM_END)       # closed with the remote
                self._release(stop_player=False)
            elif (self.image_duration and self.image_paused_at is None
                  and now - self.image_started >= self.image_duration):
                self._emit(EventType.MEDIA_ITEM_END)
                self._advance()
        self.send_update()

    def _playback_message(self):
        msg = {"generationTime": now_ms(), "state": PlaybackState.IDLE}
        if self.kind == "av" and self.owned and self.player.isPlaying():
            try:
                paused = xbmc.getCondVisibility("Player.Paused")
                msg.update(state=PlaybackState.PAUSED if paused else PlaybackState.PLAYING,
                           time=self.player.getTime(), duration=self.player.getTotalTime(), speed=1.0)
            except RuntimeError:
                pass
        elif self.kind == "image" and self.owned:
            ref = self.image_paused_at or time.time()
            msg.update(state=PlaybackState.PAUSED if self.image_paused_at else PlaybackState.PLAYING,
                       time=ref - self.image_started, duration=self.image_duration or 0.0, speed=1.0)
        elif self.pending_start:
            msg.update(state=PlaybackState.PLAYING, time=0.0, duration=0.0, speed=1.0)
        if self.kind and self.items:
            msg["itemIndex"] = self.index
        return msg

    def send_update(self, force=False):
        if not self.server or not self.server.sessions():
            return
        now = time.time()
        msg = self._playback_message()
        state = msg["state"]
        if force or state != self._last_state or (state == PlaybackState.PLAYING and now - self._last_update >= 1.0):
            self.server.broadcast(Op.PLAYBACK_UPDATE, msg)
            self._last_update = now
            self._last_state = state

    def shutdown(self):
        if self.owned or self.pending_start:
            self._release(stop_player=True)
