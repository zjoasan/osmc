# osmc-actiond

The shared action backend of the OSMC apps. One root daemon runs the privileged or
slow work of the My OSMC modules (start a service, talk to a daemon's RPC, run an
app's helper), so an app does not need its own sudo rule, JSON plumbing, timeouts,
busy dialogs and job handling.

It is started by systemd on the first request (`osmc-actiond.socket`) and exits again
after 5 idle minutes, so it costs nothing while nobody uses it.

## How to reach it

HTTP/1.0 over the Unix socket `/run/osmc-actiond.sock` (root:osmc, 0660). The caller's
uid is checked as well (SO_PEERCRED): root and members of the osmc group only. There
is no TCP port, so nothing on the network, in another network namespace or in a container can
reach it.

| Request | What it does |
|---|---|
| `GET /v1/status` | version, groups and their actions, running jobs |
| `POST /v1/action/<group>/<action>` | JSON payload in, the action's reply out; with `?async=1` (or for an async action) `202` and a job |
| `GET /v1/jobs` | recent jobs |
| `GET /v1/jobs/<id>` | one job: state, progress, text, result |
| `POST /v1/jobs/<id>/cancel` | stop it (its process group gets SIGTERM, then SIGKILL) |
| `POST /v1/jobs/<id>/detach` | nobody watches it any more: report its end in Kodi (osmc-notify) |
| `GET /v1/logs?lines=N&group=G` | what ran, how long, how it ended; never the payloads, which may hold passwords |

Every reply is one JSON object with `"ok"`. An action's reply keeps the shape its
helper gave it (`{"ok": true, "items": [...]}` or `{"ok": false, "error": "..."}`) plus
`"job"` and, when it failed, `"code"`: `not_found`, `invalid`, `failed`, `timeout`,
`cancelled`, `internal`, or one the group chose (e.g. `auth`).

Job states: `queued`, `running`, `done`, `failed`, `timeout`, `cancelled`.

### From the shell

```
osmc-action status
osmc-action call service status unit=myapp.service
osmc-action call --async --wait service start unit=myapp.service
osmc-action call myapp stop '{"all": true}'
osmc-action logs -n 20 --group myapp
curl -s --unix-socket /run/osmc-actiond.sock http://actiond/v1/status
```

Exit codes of `osmc-action`: 0 ok, 1 the action failed, 2 bad usage, 3 the backend is
not reachable, 4 the job is still running.

### From Python (Kodi or not)

`osmc_actiond_client` is installed into the system's Python, which Kodi on OSMC uses,
so the command line and Kodi share one implementation:

```python
import osmc_actiond_client as actiond
reply = actiond.call('myapp', 'list')                        # waits; raises ActionError
job = actiond.submit('service', 'start', {'unit': 'myapp.service'})
job = actiond.wait(job['id'], on_progress=print)
```

## Action groups

A package adds its actions with `/usr/lib/osmc-actiond/groups.d/<name>.json`
(`/etc/osmc-actiond/groups.d` is for local ones and wins). The daemon reads the folder
again whenever a file in it changes, so a package needs no restart hook.

```json
{
    "name": "myapp",
    "description": "My App (myapp-app-osmc)",
    "module": "/usr/lib/myapp-app-osmc/actiond-myapp.py",
    "units": ["myapp.service"],
    "notify": {"heading": "My App", "icon": "/usr/share/kodi/addons/.../icon.png"},
    "actions": {"add": {"timeout": 120}}
}
```

| Key | Meaning |
|---|---|
| `exec` | a helper speaking the protocol the existing app helpers already speak: `<exec> <action>`, one JSON object on stdin, one on stdout. Lines `@progress <percent> <text>` on stderr become the job's progress. Runs as `user` (default root). |
| `module` | a Python file loaded into the daemon, with `ACTIONS = {name: fn(payload, ctx)}` and optional `ACTION_OPTIONS`. For backends that keep state between calls, such as an RPC session. |
| `units` | systemd units the built-in `service` group may start and stop for this app |
| `notify` | heading and icon of the notification when a detached job ends |
| `actions` | per action: `timeout` (s), `async` (run as a job by default), `lock` (one at a time per group), `changes` (touch `/run/osmc-actiond/changed/<group>` afterwards), `title`. For `exec` groups this is the list of allowed actions; `"*"` allows any. |

Group files, helpers and modules must be owned by root and not writable by group or
others, and so must their folders. Anything else is refused, so a file a non-root
user can change never runs as root. This is also why group modules belong in
`/usr/lib/<package>/`, never under `/usr/share/kodi/addons` (mediacenter-addon-osmc's
postinst chowns `script.module.osmc*` to osmc).

Check a group file at build time with `/usr/lib/osmc-actiond/osmc-actiond --check FILE`.

### A module's `ctx`

`ctx.progress(percent, text)`, `ctx.cancelled()`, `ctx.run(cmd, timeout)` (an argument
list, never a shell; killed when the job is cancelled or times out), `ctx.log(msg)`,
`ctx.state_dir` (`/var/lib/osmc-actiond/<group>`, 0700, for e.g. saved credentials),
`ctx.mark_changed(*groups)`, `ctx.units()`. Raise `ActionError(message, code=...,
**extra)` for an error the user should read; it is available in the module as a global.

### Built-in groups

* `service`: `status`, `start`, `stop`, `restart` (async), `enable`, `disable`, for the
  units the groups list. A start or stop marks the owning group changed too.
* `addons`: osmc-addon-ctl with JSON replies: `status`, `list`, `enable`, `disable`,
  `register`, `update`, `remove`. osmc-addon-ctl stays the one place that knows Kodi's
  add-on database; exit code 4 (queued) becomes `"queued": true`. Installing zips and
  deleting files stay on the command line on purpose.

## The My OSMC side: the module kit in osmccommon

`script.module.osmccommon` (mediacenter-addon-osmc 3.0.808 and later) holds only generic
helpers, built from Kodi's own dialogs so the skin draws them all. It knows no app: an
app's add-on, actions and texts all come with the app's package.

| Module | What it gives |
|---|---|
| `osmc_ui` | `confirm` (with a second, No-focused question for what cannot be undone), `show_result` (a notification, or an OK dialog listing warnings), `choose`, `keyboard`, `Busy`, `label`, `row`, `refresh_folder`, the colours and shared strings |
| `osmc_actions` | `call(group, action, payload)`, and `run_job(heading, group, action, ...)`: a progress dialog while a job runs, where Cancel leaves it running in the background (the backend then sends a notification when it ends), and its result |
| `osmc_folder` | `FolderPlugin` (urls, items, the end of the folder, a call that shows what went wrong, menus and context menus, a crash guard) and `FolderSettingClass` (the module's My OSMC entry) |
| `osmc_watcher` | `FolderWatcher`: redraw the folder while it shows when `signature()` changes, not while a dialog is open, and not again after the folder redrew itself |
| `osmc_editor` | `FieldEditor`: a settings editor (select list, Check, Store, discard question, kept secrets) whose Check/Store go to the group as `{"kind", "original", "item"}` |

`mediacenter-addon-osmc/tests/kodistubs.py` fakes Kodi, so an app's tests can run the
whole chain (a fake daemon of the app, the real osmc-actiond, the app's add-on) anywhere.

## What an app ships

Everything an app needs comes with its own package and is injected into Kodi by its
.deb; before it is installed there is no trace of it in Kodi or My OSMC. In the package
folder, like any other packaged file:

```
<app>-app-osmc/files/usr/share/kodi/addons/script.module.osmcsetting.<name>/
    addon.xml                                    requires script.module.osmccommon
    resources/lib/<module>/osmc/osmc_setting.py  class OSMCSettingClass(FolderSettingClass)
    resources/lib/<module>/osmc/F?_Icon*.png
    resources/lib/<module>/plugin.py             class ...(FolderPlugin); run(handle, params)
    resources/lib/<module>/watcher.py            class Watcher(FolderWatcher)
<app>-app-osmc/files/usr/lib/<app>-app-osmc/     the group's module or helper
<app>-app-osmc/files/usr/lib/osmc-actiond/groups.d/<name>.json
<app>-app-osmc/tests/
```

The .deb must carry these files root-owned: build from a root-owned copy of `files/`
(the source tree keeps its owner). My OSMC lists the add-on as soon as it is installed
and enabled (extra_modules.py), and osmc-actiond reads the group file by itself.

Its `control` adds `osmc-actiond (>= 1.0.0), mediacenter-addon-osmc (>= 3.0.808),
osmc-addon-ctl`. Its postinst registers the add-on with `osmc-addon-ctl register
--enable` (fresh install) or `update` (upgrade) and sends `refresh_modules` to My OSMC;
prerm disables it, postrm removes it (and any `__pycache__` Kodi left in its folder).
No sudoers file is needed.

## Moving an app with its own sudo helper over

A helper that reads one JSON object on stdin and writes one on stdout already speaks the
`exec` protocol, so the helper itself does not change:

1. Add `groups.d/<name>.json`: `{"name": "<name>", "exec": "/usr/lib/<app>/<helper>",
   "actions": {"*": {}, "<slow action>": {"timeout": 90, "async": true, "lock": true}}}`.
2. In the add-on, replace the sudo call (`sudo -n <helper> <action>`) with
   `osmc_actions.call('<name>', action, payload, timeout)`; long actions become
   `osmc_actions.run_job(...)`.
3. Replace the add-on's own copies of the dialogs, the folder plumbing, the watcher loop,
   the My OSMC entry and the editor loop with the kit (`osmc_ui`, `FolderPlugin`,
   `FolderWatcher`, `FolderSettingClass`, `FieldEditor`), keeping only what is the app's own.
4. Drop the sudoers file once nothing calls the helper through sudo any more.
