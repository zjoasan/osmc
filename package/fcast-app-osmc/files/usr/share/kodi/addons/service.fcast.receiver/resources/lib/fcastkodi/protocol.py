"""FCast wire protocol: TCP server, framing and session handling.

Pure Python with no Kodi imports, so it can be tested off-box.
Implements protocol v3 and downgrades per session to v2/v1 senders.
Spec: https://docs.fcast.org/protocol/v3/
"""
import json
import logging
import socket
import struct
import threading
import time

log = logging.getLogger("fcast")

PROTOCOL_VERSION = 3
DEFAULT_PORT = 46899
MAX_PACKET_SIZE = 32000            # header.size (opcode + body) may not exceed this
_HEADER = struct.Struct("<IB")     # uint32 little-endian size, uint8 opcode


class Op:
    NONE = 0
    PLAY = 1
    PAUSE = 2
    RESUME = 3
    STOP = 4
    SEEK = 5
    PLAYBACK_UPDATE = 6
    VOLUME_UPDATE = 7
    SET_VOLUME = 8
    PLAYBACK_ERROR = 9
    SET_SPEED = 10
    VERSION = 11
    PING = 12
    PONG = 13
    INITIAL = 14
    PLAY_UPDATE = 15
    SET_PLAYLIST_ITEM = 16
    SUBSCRIBE_EVENT = 17
    UNSUBSCRIBE_EVENT = 18
    EVENT = 19


class PlaybackState:
    IDLE = 0
    PLAYING = 1
    PAUSED = 2


class EventType:
    MEDIA_ITEM_START = 0
    MEDIA_ITEM_END = 1
    MEDIA_ITEM_CHANGE = 2
    KEY_DOWN = 3
    KEY_UP = 4


# Messages a v1/v2 sender does not understand; never sent to them.
_V3_ONLY = {Op.INITIAL, Op.PLAY_UPDATE, Op.EVENT}


def now_ms():
    return int(time.time() * 1000)


def encode_packet(op, body=None):
    payload = b"" if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
    size = len(payload) + 1
    if size > MAX_PACKET_SIZE:
        raise ValueError("FCast packet too large (%d bytes)" % size)
    return _HEADER.pack(size, op) + payload


class ProtocolError(Exception):
    pass


class Handler:
    """Receiver callbacks. Everything except initial_message() may simply queue work;
    all of them are called from network threads."""

    def initial_message(self):
        return {}

    def on_connect(self, session):
        pass

    def on_disconnect(self, session):
        pass

    def on_sender_info(self, session):
        pass

    def on_command(self, session, op, body):
        pass


class Session:
    def __init__(self, server, sock, addr):
        self.server = server
        self.sock = sock
        self.addr = addr
        self.version = 1            # until the sender announces its version
        self.sender_info = {}
        self.subscriptions = set()  # EventType values
        self._send_lock = threading.Lock()
        self._closed = False

    @property
    def name(self):
        return self.sender_info.get("displayName") or self.sender_info.get("appName") or str(self.addr[0])

    def send(self, op, body=None):
        if self._closed or (op in _V3_ONLY and self.version < 3):
            return False
        try:
            data = encode_packet(op, body)
            with self._send_lock:
                self.sock.sendall(data)
            return True
        except (OSError, ValueError) as exc:
            log.debug("send to %s failed: %s", self.addr, exc)
            self.close()
            return False

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def _recv_exact(self, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("connection closed by sender")
            buf.extend(chunk)
        return bytes(buf)

    def serve(self):
        try:
            self.send(Op.VERSION, {"version": PROTOCOL_VERSION})
            while not self._closed:
                size, op = _HEADER.unpack(self._recv_exact(_HEADER.size))
                if size < 1 or size > MAX_PACKET_SIZE:
                    raise ProtocolError("invalid packet size %d" % size)
                raw = self._recv_exact(size - 1) if size > 1 else b""
                body = None
                if raw:
                    try:
                        body = json.loads(raw.decode("utf-8"))
                    except ValueError:
                        raise ProtocolError("invalid JSON body for opcode %d" % op)
                self.server._dispatch(self, op, body)
        except (OSError, ConnectionError, ProtocolError, struct.error) as exc:
            log.info("session %s ended: %s", self.addr[0], exc)
        finally:
            self.close()
            self.server._remove(self)


class FCastServer:
    def __init__(self, handler, port=DEFAULT_PORT, host=None):
        self.handler = handler
        self.port = port
        self.host = host
        self._sessions = []
        self._lock = threading.Lock()
        self._sock = None
        self._thread = None
        self._running = False

    # ---- lifecycle -------------------------------------------------------
    def _make_socket(self):
        # Prefer a dual-stack socket: avahi announces IPv6 addresses too and
        # some senders connect to whatever address mDNS returned first.
        if self.host is None and socket.has_ipv6:
            try:
                s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                s.bind(("::", self.port))
                return s
            except OSError:
                try:
                    s.close()
                except Exception:
                    pass
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host or "0.0.0.0", self.port))
        return s

    def start(self):
        self._sock = self._make_socket()
        self._sock.listen(8)
        self._sock.settimeout(1.0)
        self._running = True
        self._thread = threading.Thread(target=self._accept_loop, name="fcast-accept", daemon=True)
        self._thread.start()
        log.info("FCast server listening on port %d", self.port)

    def stop(self):
        self._running = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(3)
        for s in self.sessions():
            s.close()

    def _accept_loop(self):
        while self._running:
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError as exc:
                if self._running:
                    log.warning("accept failed: %s", exc)
                    time.sleep(0.5)
                continue
            conn.settimeout(None)
            try:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            except OSError:
                pass
            if conn.family == socket.AF_INET6 and str(addr[0]).startswith("::ffff:"):
                addr = (addr[0][7:],) + tuple(addr[1:])
            session = Session(self, conn, addr)
            with self._lock:
                self._sessions.append(session)
            threading.Thread(target=self._run_session, args=(session,),
                             name="fcast-%s" % addr[0], daemon=True).start()

    def _run_session(self, session):
        log.info("sender connected: %s", session.addr[0])
        try:
            self.handler.on_connect(session)
        except Exception:
            log.exception("on_connect failed")
        session.serve()

    def _remove(self, session):
        with self._lock:
            if session not in self._sessions:
                return
            self._sessions.remove(session)
        try:
            self.handler.on_disconnect(session)
        except Exception:
            log.exception("on_disconnect failed")

    # ---- outgoing ----------------------------------------------------------
    def sessions(self):
        with self._lock:
            return list(self._sessions)

    def broadcast(self, op, body=None):
        for s in self.sessions():
            s.send(op, body)

    def broadcast_event(self, event):
        msg = {"generationTime": now_ms(), "event": event}
        for s in self.sessions():
            if event.get("type") in s.subscriptions:
                s.send(Op.EVENT, msg)

    # ---- incoming ----------------------------------------------------------
    def _dispatch(self, session, op, body):
        if not isinstance(body, dict):
            body = {}
        if op == Op.PING:
            session.send(Op.PONG)
        elif op in (Op.PONG, Op.NONE):
            pass
        elif op == Op.VERSION:
            try:
                version = int(body.get("version", 1))
            except (TypeError, ValueError):
                version = 1
            session.version = max(1, min(version, PROTOCOL_VERSION))
            log.info("sender %s speaks FCast v%d (using v%d)", session.addr[0], version, session.version)
            if session.version >= 3:
                session.send(Op.INITIAL, self.handler.initial_message())
        elif op == Op.INITIAL:
            session.sender_info = body
            self.handler.on_sender_info(session)
        elif op in (Op.SUBSCRIBE_EVENT, Op.UNSUBSCRIBE_EVENT):
            event = body.get("event") or {}
            etype = event.get("type") if isinstance(event, dict) else None
            if isinstance(etype, int):
                if op == Op.SUBSCRIBE_EVENT:
                    session.subscriptions.add(etype)
                else:
                    session.subscriptions.discard(etype)
        else:
            self.handler.on_command(session, op, body)
