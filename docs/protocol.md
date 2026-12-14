# HTTP and WebSocket protocol

All messages are JSON and carry `type` and `v` (schema version, currently `1`). The pydantic
models in `armlab/protocol.py` are the single source of truth.

The server listens on a loopback address only (`127.0.0.1` by default; other hosts are rejected
when the configuration is loaded). Default port: 8000.

## Pairing and control

The CLI obtains an expiring, single-use link. The agent binds the link to the browser's exact
loopback host and port, which may differ from the server's bound port when using SSH forwarding.
The browser removes the fragment from its address and exchanges the ticket at
`POST /api/session`. The response sets an HttpOnly, SameSite=Strict cookie and returns two
values. The cookie name includes the browser host and port so separate tunnels to the same
agent can coexist in one browser. The browser proof is scoped to the origin and tab session,
so a reload can get a fresh tab. The tab token stays in page memory. Open a new paired link
to start another independent tab.

Send `X-Armlab-Tab` with API calls and open the WebSocket with subprotocols `armlab.v1` and
the tab token. The server selects only `armlab.v1`. Camera URLs use the browser cookie for
same-origin image requests. The socket's status message includes `operator` for that tab.
`POST /api/session/take` requires a live socket and refuses while another tab has control.
`POST /api/session/release` gives up control. A viewer can send stop and emergency stop.
Other commands and changes require control. Long enough loss of the operator connection still
ends an unattended recording even if viewers are connected.

The browser receives 401 when pairing is required, 403 when it lacks the tab or operator
credential, and 409 when control is unavailable. Sessions clear when the agent stops.
Compare the response before reporting a confirmed E-STOP.

The unauthenticated `GET /api/health` returns just the panel protocol revision. `armlab status`
uses the private local key to read status. That key also authorizes creating pairing tickets.
The shutdown key has a separate purpose. The system assumes a trusted local OS account and a
verified SSH host. See the [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)
and [WebSocket guidance](https://cheatsheetseries.owasp.org/cheatsheets/WebSocket_Security_Cheat_Sheet.html).

## Endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/` | The panel |
| GET | `/api/status` | Current `StatusSnapshot` |
| POST | `/api/cmd` | Send a command; returns `ack`, `error`, or `pending` for a tracked command |
| GET | `/api/cmd/{request_id}` | Current result of a tracked command |
| POST | `/api/estop` | Emergency stop (no body, fast path) |
| POST | `/api/stop` | Stop (fast path) |
| POST | `/api/datasets/{name}/delete?dataset_id=...` | Move a writable dataset to its trash. Returns `{ok, moved_to}` or `{ok: false, error}` with 400 (bad name), 404 (missing), 409 (busy, ambiguous or stale selection) or 500 (move failed). |
| GET | `/api/hub` | Who the computer is logged in as on Hugging Face: `{user, orgs}` or `{user: null, reason}`. Never the token |
| GET | `/api/targets` | The SSH targets of `targets.yaml`: `{targets: [{name, ssh}], error?}` |
| GET | `/api/jobs?limit=50` | Background jobs, newest first: `id`, `kind`, `dataset`, `state` (`queued`, `running`, `done`, `failed`, `cancelled`, `lost`), `progress`, `phase`, `message`, `result`, times |
| POST | `/api/jobs` | `{kind, dataset, dataset_id, params}` starts one: 202 `{id}`, 400 for a bad request, 409 for a selection conflict or a busy dataset. Kinds: `delete_episodes` (`params.episodes`: numbers from 0), `hub_push` (`params.repo_id`, `private` (default true), `license`), `ssh_send` (`params.target`) |
| GET | `/api/jobs/{id}/log?tail=200` | The end of a job's output |
| POST | `/api/jobs/{id}/cancel` | Stop a waiting or running job |
| POST | `/api/shutdown` | Shut the agent down cleanly (park, close the dataset); used by `armlab stop`. Needs the `X-Armlab-Stop-Token` header with the token `armlab start` gave the agent; 403 otherwise, and always 403 for an agent started without a token |
| GET | `/api/camera.mjpg` | MJPEG live preview (503 when the preview is off) |
| GET | `/api/camera/snapshot.jpg` | One full-size JPEG |
| GET | `/api/datasets` | Datasets found under the write and read roots |
| GET | `/api/config` | Safe summary of the device configuration |
| WS | `/ws` | Status stream (server → client) and pings (client → server) |

## Commands (`POST /api/cmd`)

```json
{"type": "teleop_start", "args": {}}
```

| `type` | `args` | Note |
|---|---|---|
| `connect` | — | |
| `disconnect` | `{"park": bool}` | `park: true` goes to the rest pose first (IDLE only) |
| `teleop_start` | — | |
| `stop` | — | hold, torque on |
| `estop` | — | hold and latch |
| `estop_reset` | — | |
| `rest_save` | — | save the current follower pose as the rest pose |
| `rest_go` | — | interpolate to the rest pose |
| `park` | — | `rest_go`, then torque off and disconnect |
| `calib_write` | `{"arm": "follower"\|"leader"\|"both"}` (default `"both"`; the panel sends it) | write the calibration file to the motors |
| `record_start` | `{"dataset", "task", "episodes", "episode_s", "countdown_s"}` | prepare a recording session |
| `record_next` | `{"expected_phase_token"?}` | start, skip the countdown, finish or queue the next episode |
| `record_start` with `"append": true` | (with the other `record_start` arguments) | add episodes to the existing dataset; `range` error when it does not fit this setup |
| `record_rerecord` | `{"expected_phase_token"?}` | discard the current episode |
| `record_stop` | `{"expected_phase_token"?}` | close the session, saving an episode that has enough frames |
| `preview_set` | `{"mode"?: "off"\|"low"\|"normal", "fps"?: 0<x≤60, "width"?: 320\|640}` | any subset; applied while running, recording is not affected |
| `camera_reconnect` | — | reopen only the camera now, in the background (IDLE, TELEOP, or between episodes); the ack means it started, the outcome shows in `camera.problem`. The agent also does this by itself when the camera goes silent |

Replies:

```json
{"type": "ack",   "v": 1, "id": "…", "cmd": "teleop_start", "t": 1733760000.123}
{"type": "error", "v": 1, "id": "…", "cmd": "teleop_start", "code": "busy", "message": "state=RECORDING"}
```

Error codes: `schema` (invalid body), `range` (value out of range), `busy` (not allowed in this
state), `version`, `internal`, `unsupported` (known but not implemented), `stale_phase` (the
recording phase changed since the client read it).

The panel adds a client-generated `request_id` to ordinary commands. A command not taken from the
queue within two seconds is answered `cancelled` if it could still be withdrawn; one that has
started may be answered `pending`, and the client then polls `GET /api/cmd/{request_id}`. The
same id with the same body returns the stored result while it is kept in memory; after a restart
or eviction the GET returns 404.

## Status (`/ws`, about 10 Hz)

```json
{
  "type": "status", "v": 1, "t": 1733760000.2, "seq": 4211,
  "state": "TELEOP",
  "hz": 59.8,
  "failure_hint": null,
  "joints": {
    "follower": {"shoulder_pan": 0.3, "shoulder_lift": -81.5, "elbow_flex": 88.8,
                 "wrist_flex": 75.8, "wrist_roll": 2.1, "gripper": 7.0},
    "leader":   {"…": 0.0}
  },
  "temp_c":    {"follower": {"shoulder_pan": 27}, "leader": {}},
  "voltage_v": {"follower": 12.5, "leader": 5.5},
  "calibration": {"follower": {"id": "follower_arm", "match": true, "sha256": "…"},
                  "leader":   {"id": "leader_arm",   "match": true, "sha256": "…"}},
  "job": {"dataset": null, "episode": null, "frame": null, "elapsed_s": null,
          "phase": null, "save_elapsed_s": null},
  "camera": {"fps": 30.0, "age_ms": 12, "preview_age_ms": 53,
             "preview_stale": false, "preview": "normal",
             "preview_fps": 30, "preview_width": 320, "problem": null},
  "host": {"cpu_agent_pct": 22.0, "cpu_total_pct": 11.5, "cpu_cores": 6},
  "ports": {"follower": true, "leader": true},
  "clients": 1,
  "versions": {"agent": "0.1.0", "lerobot": "0.4.4", "lerobot_commit": null}
}
```

- Joint values are LeRobot's: body joints in degrees from the middle of the calibrated range
  (LeRobot's SO-101 default), gripper 0…100. Voltage in volts, temperature in °C.
- `health_samples` gives, per arm, the age of the last health reading, suspicious servos and
  whether the reading is live.
- `worker_stale` is true when the worker is late, independent of background saving.
- `cameras` lists every configured camera by its name in the device file: `primary` (the one the
  preview and `camera` describe), `age_ms` of its newest capture and `problem` (`"no frames"`). It is
  empty while disconnected. `ready` is the agent's own answer to "would a recording observation get
a frame from this camera now" (newest capture under 200 ms old); the record button, the checklist
and the agent's refusal all follow it. `problem` means silent for seconds. The agent reopens only the primary camera by itself; a silent second
  camera is named in the warning, and no episode is recorded until it delivers frames again.
- `camera.age_ms` is the age of the newest captured frame. `preview_age_ms` is the age of the
  frame behind the newest JPEG and `fps` the JPEG output rate over the last two seconds, measured
  on the agent (what reaches the browser depends on the network). With `preview_stale` the panel
  drops the image.
- `host` is the CPU load of the agent's computer, refreshed once per second.
  `cpu_agent_pct` is the agent process (100 = one core, like `top`); `cpu_total_pct` is the share
  of all cores (Linux only, `null` elsewhere). `temp_c` is the hottest processor (CPU/SoC/GPU) sensor in
  °C (Linux sysfs, refreshed every 5 s; `null` on macOS/Windows or when nothing is readable).
  It is optional: older clients ignore it.
- `ports` says whether each arm's USB device path exists. It is a filesystem check; motor power
  is only verified by `connect`.
- Fields not measured yet are `null`.

`host.disk_free_gb` is the free space where recordings are written. `job.last_episode` describes
the newest saved episode (`index`, `frames`, `wall_s`, `dup_frames`, `late_ticks`,
`max_tick_late_ms`, `camera_wait_max_ms`, `timing_ok`). `/api/datasets` entries also carry
`problems` (dataset findings) and `timing_problems` (episodes marked).

Use the opaque `dataset_id` from that list together with the dataset name. Pass it at the
top level of a job request, in the delete query, or in the `record_start` arguments for
`append: true`. Never send a filesystem path. A `linked` row is informational only.
Legacy name-only clients must select an unambiguous dataset. On a stale or ambiguous
selection, refresh the list and ask the operator to choose again. Append reports a
`range` command error for a mismatched folder. The ID identifies a directory, not a data revision.

In `/api/datasets`, `recording_status` is `in_progress` for an open session, `complete` for a
dataset closed successfully, `repaired` for one cleaned up after a crash or a failed save,
`incomplete` for one that failed or was cut short, `invalid` for a closed one that failed its
check, and `null` for datasets that predate this
field.

## `failure_hint`

`link_lost`, `overtemp`, `undervolt`, `calib_mismatch`, `port_swap`, `save_failed`.

A lost camera is not a failure: it is reported in `camera.problem` and the arm keeps working.

## Requests from browsers

The agent listens on loopback only, but any web page open in your browser could still send it
requests. The agent therefore refuses (HTTP 403, logged) every request that:

- names a host other than `localhost`, `127.0.0.1` or `[::1]` in its `Host` header (a site
  whose name was made to resolve to 127.0.0.1, known as DNS rebinding), or
- changes something (`POST`, the `/ws` WebSocket) and carries an `Origin` other than the
  panel's own address. Browsers always send `Origin` on such requests from another site.

Clients that send no `Origin`, such as `curl`, scripts and `armlab stop`, are not affected. Through
`armlab connect` the panel opens at `http://localhost:<port>`, which passes both checks.

## WebSocket heartbeat

The agent pushes a `status` message about ten times a second. The client answers with any text
frame (the panel sends `ping`, at most every 500 ms and only after a status arrives, because
background tabs throttle timers). A client that sends nothing for `safety.client_ping_timeout_s`
(5 s by default) is dropped: the agent closes the socket and logs the reason (`ping timeout`,
`client closed (code ...)` or a send/receive failure). When the last client is gone the agent
reacts as described in [usage.md](usage.md#if-the-browser-disconnects).

The panel closes and reopens its socket when no status arrives for 6 s (`STATUS_TIMEOUT_MS`).
This limit must not be shorter than the agent's ping timeout: with a shorter one a slow link made
the page reconnect in a loop. The close code and reason are shown in the panel's log. Reconnect
delays are 1, 2 and then 5 s.

## Versioning

When the schema changes, `v` is incremented (now `1`); the panel shows a warning when a `status`
message carries a `v` it does not know.
