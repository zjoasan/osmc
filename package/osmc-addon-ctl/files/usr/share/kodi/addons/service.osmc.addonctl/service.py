"""service.osmc.addonctl - performs osmc-addon-ctl requests inside a running Kodi.

Listens on a Unix socket (one JSON request per line, one JSON reply per line) and
applies the requests with Kodi's internal JSON-RPC (xbmc.executeJSONRPC) and builtins,
so the web server / remote-control settings don't matter and Kodi's add-on cache is
never out of step with its database. Also drains requests that osmc-addon-ctl queued
while this service was not reachable.
"""
import contextlib
import fcntl
import json
import os
import re
import socketserver
import threading
import time

import xbmc
import xbmcaddon
import xbmcvfs

ADDON = xbmcaddon.Addon()
SELF_ID = ADDON.getAddonInfo("id")
ADDON_ID = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")
STATE_DIR = "/var/lib/osmc-addon-ctl"
QUEUE_DIR = os.path.join(STATE_DIR, "queue")
LOCK_FILE = os.path.join(STATE_DIR, "lock")
SOCKET_PATHS = ["/run/osmc-addon-ctl/ctl.sock", xbmcvfs.translatePath("special://temp/osmc-addon-ctl.sock")]
PROPS = ["name", "version", "enabled", "installed", "path"]

OP_LOCK = threading.Lock()      # one add-on operation at a time (socket and queue)


def log(msg, level=xbmc.LOGINFO):
    xbmc.log("[%s] %s" % (SELF_ID, msg), level)


class CmdError(Exception):
    def __init__(self, msg, code=3):
        super().__init__(msg)
        self.code = code


# --------------------------------------------------------------------------- Kodi helpers

def rpc(method, params=None):
    req = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        req["params"] = params
    resp = json.loads(xbmc.executeJSONRPC(json.dumps(req)))
    if "error" in resp:
        err = resp["error"]
        raise CmdError("%s: %s" % (method, err.get("message", err) if isinstance(err, dict) else err))
    return resp.get("result")


def details(addon_id):
    try:
        return rpc("Addons.GetAddonDetails", {"addonid": addon_id, "properties": PROPS})["addon"]
    except CmdError:
        return None                          # Kodi answers "Invalid params" for unknown ids


def set_enabled(addon_id, enabled):
    rpc("Addons.SetAddonEnabled", {"addonid": addon_id, "enabled": enabled})


def rescan(addon_id=None, present=True, timeout=10.0):
    """Make Kodi rescan its add-on directories; optionally wait until addon_id is (or is no longer) known."""
    xbmc.executebuiltin("UpdateLocalAddons", True)
    if addon_id is None:
        return None
    deadline = time.monotonic() + timeout
    while True:
        d = details(addon_id)
        if (d is not None) == present or time.monotonic() >= deadline:
            return d
        time.sleep(0.25)


def require(addon_id):
    d = details(addon_id)
    if d is None:
        raise CmdError("%s: not registered in Kodi" % addon_id, code=1)
    return d


def not_self(addon_id, what):
    if addon_id == SELF_ID:
        raise CmdError("%s: cannot %s itself while running; stop mediacenter and use --offline" % (SELF_ID, what))


# --------------------------------------------------------------------------- commands

def cmd_ping(req):
    return {"kodi": xbmc.getInfoLabel("System.BuildVersion"), "service": ADDON.getAddonInfo("version")}


def cmd_status(req):
    d = details(req["addon"])
    if d is None:
        return {"addonid": req["addon"], "registered": False, "enabled": False}
    d["registered"] = True
    return d


def cmd_list(req):
    params = {"properties": PROPS}
    if req.get("enabled") is not None:
        params["enabled"] = bool(req["enabled"])
    return {"addons": (rpc("Addons.GetAddons", params) or {}).get("addons", [])}


def cmd_rescan(req):
    rescan()
    return {"message": "add-on directories rescanned"}


def cmd_register(req):
    aid = req["addon"]
    d = rescan(aid, present=True)
    if d is None:
        raise CmdError("%s: Kodi did not find it after a rescan; is addon.xml in an add-on directory "
                       "and does Kodi accept its dependencies?" % aid)
    if req.get("enable") and not d.get("enabled"):
        set_enabled(aid, True)
    state = "enabled" if require(aid).get("enabled") else "disabled"
    return {"message": "%s: registered (%s, version %s)" % (aid, state, d.get("version"))}


def cmd_enable(req):
    aid = req["addon"]
    require(aid)
    set_enabled(aid, True)
    return {"message": "%s: enabled" % aid}


def cmd_disable(req):
    aid = req["addon"]
    not_self(aid, "disable")
    require(aid)
    set_enabled(aid, False)
    return {"message": "%s: disabled" % aid}


def cmd_update(req):
    aid = req["addon"]
    d = rescan(aid, present=True)
    if d is None:
        raise CmdError("%s: not registered in Kodi" % aid, code=1)
    msg = "%s: version %s" % (aid, d.get("version"))
    if d.get("enabled") and d.get("type") == "xbmc.service" and req.get("restart", True):
        if aid == SELF_ID:
            msg += " (restart mediacenter to run the new code)"
        else:
            set_enabled(aid, False)          # Kodi stops the service ...
            time.sleep(1)
            set_enabled(aid, True)           # ... and starts the new code
            msg += ", service restarted"
    return {"message": msg}


def cmd_remove(req):
    """Disable and let Kodi forget it. Kodi only forgets add-ons whose files are gone,
    so osmc-addon-ctl calls this once before deleting the files and once after."""
    aid = req["addon"]
    not_self(aid, "remove")
    d = details(aid)
    if d is None:
        rescan()
        return {"message": "%s: not registered" % aid}
    if d.get("enabled"):
        set_enabled(aid, False)
    still = rescan(aid, present=False, timeout=5) is not None
    return {"message": "%s: disabled, %s" % (aid, "still registered because its files are still present"
                                             if still else "removed from Kodi")}


COMMANDS = {"ping": cmd_ping, "status": cmd_status, "list": cmd_list, "rescan": cmd_rescan,
            "register": cmd_register, "enable": cmd_enable, "disable": cmd_disable,
            "update": cmd_update, "remove": cmd_remove}
NEEDS_ID = {"status", "register", "enable", "disable", "update", "remove"}


def dispatch(req):
    cmd = req.get("cmd")
    if cmd not in COMMANDS:
        raise CmdError("unknown command %r" % cmd)
    if cmd in NEEDS_ID:
        aid = req.get("addon")
        if not isinstance(aid, str) or not ADDON_ID.match(aid) or aid in (".", ".."):
            raise CmdError("invalid add-on id %r" % aid)
    with OP_LOCK:
        result = COMMANDS[cmd](req)
    if cmd not in ("status", "list", "ping"):
        log("%s %s -> %s" % (cmd, req.get("addon") or "", result.get("message")))
    return result


# --------------------------------------------------------------------------- queue

@contextlib.contextmanager
def file_lock():
    fd = None
    for flags in (os.O_RDWR | os.O_CREAT, os.O_RDONLY):
        try:
            fd = os.open(LOCK_FILE, flags, 0o664)
            break
        except OSError:
            continue
    try:
        if fd is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        if fd is not None:
            os.close(fd)


def drain_queue():
    try:
        names = sorted(n for n in os.listdir(QUEUE_DIR) if n.endswith(".json") and not n.startswith("."))
    except OSError:
        return
    if not names:
        return
    with file_lock():
        for name in names:
            path = os.path.join(QUEUE_DIR, name)
            try:
                with open(path) as fh:
                    req = json.load(fh)
                dispatch(req)
            except FileNotFoundError:
                continue                     # someone else applied it
            except Exception as exc:
                log("queued %s failed: %s" % (name, exc), xbmc.LOGWARNING)
            with contextlib.suppress(OSError):
                os.unlink(path)


# --------------------------------------------------------------------------- socket server

class Handler(socketserver.StreamRequestHandler):
    timeout = 30

    def handle(self):
        try:
            req = json.loads(self.rfile.readline(65536).decode("utf-8"))
            resp = {"ok": True, "result": dispatch(req)}
        except CmdError as exc:
            resp = {"ok": False, "error": str(exc), "code": exc.code}
        except Exception as exc:
            log("request failed: %r" % exc, xbmc.LOGERROR)
            resp = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc), "code": 3}
        with contextlib.suppress(OSError):
            self.wfile.write((json.dumps(resp) + "\n").encode("utf-8"))


def start_server():
    for path in SOCKET_PATHS:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)              # stale socket from a crashed Kodi
            server = socketserver.UnixStreamServer(path, Handler)
            os.chmod(path, 0o660)
            log("listening on %s" % path)
            return server, path
        except OSError as exc:
            log("cannot listen on %s: %s" % (path, exc), xbmc.LOGWARNING)
    return None, None


def main():
    monitor = xbmc.Monitor()
    server, path = start_server()
    if server:
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5},
                         name="osmc-addonctl", daemon=True).start()
    drain_queue()
    while not monitor.waitForAbort(5):
        drain_queue()
    if server:
        server.shutdown()
        server.server_close()
        with contextlib.suppress(OSError):
            os.unlink(path)
    log("stopped")


if __name__ == "__main__":
    main()
