# Architecture

arm-lab is a single Python process (the *agent*) that runs on the computer the arms are
plugged into. It serves a web panel on `127.0.0.1` only; another computer reaches it through an
SSH tunnel (see [remote.md](remote.md)).

```
browser ──(SSH tunnel or local)──▶ agent: armlab serve          (one process, 127.0.0.1)
                                     │
  ┌──────────────────────────────────┼──────────────────────────────────────┐
  │ main thread (asyncio)            │ HardwareWorker (one thread)          │
  │  FastAPI: HTTP, /ws, MJPEG       │  arm buses, camera, open dataset     │
  │  never touches hardware          │  state machine, command queue        │
  └──────────────┬───────────────────┴─────────────────┬────────────────────┘
                 │ Command (queue.Queue)  ───────────▶  │
                 │ ◀── StatusSnapshot (locked swap)     │
  PreviewEncoder thread: camera.read_latest() → small JPEG, newest frame only
  (LeRobot's own camera capture thread is left alone)
```

## Rules

1. **The `HardwareWorker` is the only owner of the hardware.** Both arm buses, the camera and the
   open `LeRobotDataset` are used from this one thread. The Feetech bus has no lock and shares
   one `GroupSyncRead`; two threads reading at once corrupt packets.
2. **The web layer never touches hardware.** Requests become commands; status is read from the
   latest snapshot.
3. **Health readings happen inside the worker** (voltage and temperature every `loop.health_every_n`
   control ticks, twice a second by default)
   and are published in the snapshot.
4. **The preview stays off the control path.** It only *peeks* at the newest frame
   (`read_latest`, non-blocking, never consumes a frame). Recording is the only consumer of
   camera frames, so the preview can never starve it. Frames are picked by capture timestamp,
   so a rate limit decimates evenly instead of beating against the camera clock. JPEGs are made
   only while a viewer is subscribed to the stream; with nobody watching the thread sleeps.
5. **Teleoperation does not read the camera**; it only reads and writes joint positions, which
   keeps the loop at 60 Hz.
6. **All LeRobot imports are lazy** and live in `armlab/hw/lerobot_backend.py`,
   `armlab/hw/lerobot_compat.py` and `armlab/recording.py`. The package imports and the mock
   device runs without LeRobot.
7. **What depends on LeRobot's inner parts is in `armlab/hw/lerobot_compat.py`**, with the versions
   that fit: the motor bus port, the video encoder settings and the episode writer. Another LeRobot
   release changes that file first.

## State machine

States: `DISCONNECTED`, `CONNECTING`, `IDLE`, `TELEOP`, `RECORDING`, `RESETTING`, `SAVING`,
`REPLAY`, `PARKING`, `POLICY`, `ERROR`, `ESTOP`. Allowed commands and transitions are defined in
`armlab/state.py`; a command that is not allowed in the current state is answered with
`error{code: "busy"}` and changes nothing. `stop` and `estop` are accepted in every state.

| From | Command / event | To | Note |
|---|---|---|---|
| DISCONNECTED | `connect` | CONNECTING → IDLE | failure → ERROR |
| IDLE | `teleop_start` | TELEOP | follower ramps smoothly to the leader pose |
| IDLE | `record_start` | RECORDING (user-paced phases) | |
| TELEOP | `record_start` | IDLE → RECORDING | the arm is held while the dataset opens, then approaches the leader |
| IDLE | `rest_go` / `park` | PARKING → IDLE / DISCONNECTED | needs a saved rest pose |
| IDLE | `policy_home` | PARKING → IDLE | to the start pose of the loaded model |
| IDLE | `policy_start` | POLICY → IDLE | ends after its time, with `stop`, or when the model, the camera or the operator is gone |
| IDLE | `replay_home` | PARKING → IDLE | to the first pose of the loaded episode; simulated and mock arm only |
| IDLE | `replay_start` | REPLAY → IDLE | ends after the last frame, with `stop`, or when the operator is gone |
| IDLE | `disconnect {park}` | PARKING → DISCONNECTED, or DISCONNECTED | park only from IDLE |
| TELEOP | `stop` | IDLE | hold position, torque on |
| RECORDING | episode end / `record_next` | SAVING or RESETTING | |
| any | `estop` | ESTOP | hold (or torque off) and latch |
| ESTOP | `estop_reset` / `disconnect` | IDLE / DISCONNECTED | the arm is never moved automatically |
| any | safety trigger | ERROR | with a `failure_hint` |
| ERROR | `connect` / `disconnect` | CONNECTING / DISCONNECTED | |
| IDLE, TELEOP, RESETTING between episodes | silent camera, or `camera_reconnect` | unchanged | only the camera is reopened, on its own thread; the arms keep working |
| RECORDING | camera stops delivering frames | RESETTING ("ready") | that episode is discarded; the session stays open |

## Commands and the fast path

HTTP request → `Command{type, v, id, args}` → queue → the worker drains the queue at the start of
each tick → `ack`/`error` returns through a future (2 s timeout). `stop` and `estop` also set a
`threading.Event` that the worker checks at the start of each tick and inside waits; the
request-to-hold latency is logged as `estop_latency_ms`.

While an episode is encoded (`SAVING`) a background thread writes it and the follower keeps
following the leader.

A replay (`armlab/replay.py`) reads the whole episode on the web side, with the dataset held like for
a delete. The control loop only gets the array in memory, so a dataset that is deleted afterwards
does not disturb it.

## Status

The worker publishes an immutable `StatusSnapshot` (sequence number, locked swap). An asyncio
task pushes it over `/ws` at about 10 Hz. A slow client never slows the worker: each client only
ever holds the newest snapshot. The schema is in [protocol.md](protocol.md).

## What the page may load

Both panels are served with a Content-Security-Policy that allows only the agent's own files and forbids
other pages from framing them, so the controls and the emergency stop cannot be overlaid by another site.
The old panel also needs `unsafe-eval` for Alpine.js, and its one inline script is allowed by its hash.

## Browser disconnects

The panel pings over the WebSocket; no ping for `client_ping_timeout_s` counts as gone.

| State | Behaviour |
|---|---|
| IDLE | unchanged |
| TELEOP | continues (a person is at the leader arm) |
| RECORDING / RESETTING | the episode being recorded is discarded, the dataset is finalised |
| POLICY, REPLAY | the arm is held at once, without the grace period of a recording |
| SAVING | finishes |

## Safety

- `stop` holds position with torque on. `estop` holds and latches (`estop_mode: hold`; with
  `torque_off` the arm goes limp and may fall). `disconnect` turns torque off.
- Temperature and voltage thresholds come from `safety.yaml`. A stop-level reading must repeat
  `confirm_readings` times in a row, because a single corrupted serial read can report a wildly
  wrong temperature.
- Joint goals are clipped to the calibration range minus a margin and limited per tick by
  `max_relative_target`. Moves (teleop start, rest pose) are interpolated.
- Calibration is never written without an explicit, confirmed `calib_write`, and LeRobot's
  interactive calibration is never triggered (`connect(calibrate=False)`).
- **Software stop does not replace a physical one.** Keep the follower's power supply within
  reach when trying anything new.

## Panel

The panel at `/` is a React and TypeScript application (`web/`). Its compiled files are part of the
package (`armlab/web/static/app/`), so users need no Node, and nothing comes from a CDN: it works offline
through a tunnel. Two update paths keep it smooth:

- **Fast path** (`/ws/live`): camera pictures and joint values go straight to the 3D view, the pictures
  and the joint table, without passing through React.
- **Slow path** (`/ws`): the state of the arm, which buttons may be pressed, messages, forms and lists
  follow the status message.

The old panel at `/old` (`armlab/web/templates/`, `armlab/web/static/js/`, Alpine.js) uses the same agent
and stays for one version.

Colour carries meaning only (green ok, amber warning, red danger); the emergency stop is always
visible and bound to the Space key.

## AI apps

`armlab/assistant/` holds the tools that an AI app may use, their guidance and their limits. Claude and
Codex reach them through `mcp-bridge/`, a small program of its own that turns the two addresses of
[protocol.md](protocol.md#keys-of-ai-apps) into MCP. It has no tools itself: it asks the agent for the
list, so it needs no update when a tool is added, and its packages stay out of the environment that
moves arms.

- **What an app must not do is not among the tools.** Moving or connecting a real arm, clearing an
  E-STOP, settings, deleting, uploading, and starting or cancelling a training have no tool. The
  guidance for the model is no protection.
- **The guidance is short** (`armlab/assistant/instructions.py`): Claude Code cuts it after 4096 characters
  and does not say so. What only one tool needs stands with that tool; how to build a scene comes with
  `scene_shapes`. A key that may only look is not told about tools that it does not have.
- **Hints say what a tool can lose** (`destructive` for replacing a scene and for new places of the objects),
  and an app may ask you first because of them. `arm_stop` has no such hint although it ends a take, as the
  button does: nothing may stand between somebody who says stop and the arm.
- **Tools work in four threads of their own**, so an app cannot take those of the panel. Checking a key
  reads memory only, and `arm_stop` runs in the event loop: neither waits for the disk or a slow tool.
- **Recorded pictures require a separate key permission.** `armlab/stills.py` selects up to eight
  frames inside one episode in a low-priority child process. It stops when recording starts,
  and keeps the JPEGs in memory.
- **Every answer is made field by field**, and every text in it passes `mask_paths`, which takes out the
  folders of arm-lab, the home folder and known kinds of credentials. It cannot know a secret that somebody
  wrote into a name or a note.
- **The bridge knows the agent only by its address** on this computer. A program of the same computer that
  takes this port while arm-lab is off would get the key: it can do no more than the key allows, and the key is
  deleted in Settings.
- **Only the control thread decides whether an app may move the arm** (`armlab/assisted.py`), at the moment
  when it carries out the command: the arm is simulated, a person allowed it in the tab that has control,
  nothing else moves, nobody pressed Stop since the app looked, and the permission is still the one under
  which the tool began (`grant`: each time a person switches it on, it gets a new number). A tool that is too late is refused.
  Each step of a tool has an id. When the app goes away, the bridge closes its connection, the tool is
  cancelled, and the control thread stops what that id moves, or refuses it when it still waits in line.
  The tools that connect the simulated arm and select a scene use the existing target switch. Its release,
  scene and connect commands carry the same permission and stop count. A person can interrupt any step.
  The selected scene is checked again before release, while edits through the scene store are excluded.
- **`sim_pick_place` plays a plan and does not improvise.** A process of its own
  (`armlab/sim/pickplace.py`) looks for grips and places to let go, plays each way in the physics of the
  scene with the speed and limits of the agent, and repeats it 12 times with small differences. It takes
  the first that always works, or else the best. The plan is played only if the arm and the objects are
  still where they were.
- **A suggestion is a note, not a command** (`armlab/assistant/proposals.py`). It holds what the form of the
  panel would hold. Price and approval are made when a person asks for them there, and a suggestion is
  compared with the dataset or the training again each time it is shown. Episode label suggestions
  are kept here too, separate from the dataset, and merged under the same file lock.
- Checking a scene is a process of its own with low priority, as in the panel. The app has its own checker,
  so it does not end the check of a person.

## The assistant in the panel

The chat of the panel uses the same tools, with a model that the person pays for with a key of their
own. `armlab assistant setup` installs it.

- **It is a process of its own, in an environment of its own** (`assistant/`): the packages of the
  provider never meet those of LeRobot, and when it hangs or breaks the arm does not notice. It keeps
  nothing. The agent gives it the key of the provider on stdin and a key for the tools that ends with
  it; no route takes or tells the key of the provider.
- **The agent does not believe it** (`armlab/assistant/room.py`). Steps are noted where the calls
  arrive, and what it says is checked line by line.
- **Money is put aside first** (`armlab/assistant/spending.py`). Before each request the most that it
  can cost, by an estimate from its size, is written to the disk, under a file lock that two agents of a
  computer share; the true cost replaces it afterwards. What is put aside never passes the monthly
  limit. The limit of a turn is softer: the request that passes it is the last one.
- **A card asks before anything begins.** Making episodes, testing models, replacing a scene and
  training wait for a person. The press is on the disk before it begins, so nothing begins twice.
  Just before, the card is made again from the very parameters that the job gets, and must be
  equal. A training starts only where the panel shows its price.
- **Stop is short.** It ends the calls of the turn in the agent, without waiting for the process, and
  the process if it does not listen. Whoever stops the arm also ends the turn. The word alone is
  enough: "stop" is never sent to a model.
- **Files are read and written in threads**, because E-STOP comes through the same event loop. A disk
  that hangs ends the turn as not saved, and the chat goes on.
- **A chat is a file to which lines are only added** (`armlab/assistant/chats.py`). The provider binds
  the model's thinking to everything before it: a changed letter would end the chat, so the messages are kept
  as they came, together with the guidance and the tools of its first day.

## Trained models

A model runs in a process of its own (`armlab/policy_server.py`), so PyTorch never shares the
interpreter with the control loop, and a model that crashes or hangs cannot delay a stop.

```
worker (60 Hz) ── camera + joints ──▶ model process
               ◀── plan: 100 steps ──
plan → speed limit → joint limits, max_relative_target → write_goal
```

- `armlab/policy.py`: `PolicyClient` talks to the process from threads of its own; the control loop
  only hands over an observation and picks up a finished plan. `ChunkPlayer` plays a plan by the
  time its observation was taken, between the 30 Hz steps too, and blends into the next one.
  `PolicyRun` is one attempt and decides when it is over.
- `armlab/hw/lerobot_policy.py` loads the model with LeRobot, without network access.
- `armlab/jobs/pull_model.py` downloads a model at the commit of its training, and
  `armlab/policymodels.py` reads the start pose, the frame rate, the cameras and the calibration
  from its recordings. Models are in `<data>/models/`, the results of the tries in `<state>/tries/`.

## Background jobs

Uploads, copies and dataset edits run as separate processes (`python -m armlab.jobs.runner`),
detached from the agent and at lower priority: they never share the interpreter with the 60 Hz
loop or the event loop. A job is one JSON file plus its output in `<state>/jobs/`. The manager in
the agent writes a record only while it waits or after its process died; the running job writes it
otherwise, and cancelling is a flag file the job watches.

The catalog derives an opaque folder ID from the normalized resolved path and the directory's
filesystem identity. Job submission resolves the name and ID against the current catalog.
The runner checks the folder again before dispatch. Editing requires the writable root.
Foreground commands resolve aliases before taking the lock. Locks remain conservative:
datasets with the same final folder name serialize even when their IDs differ.

`armlab sim generate` queues such a job (`armlab/jobs/sim_generate.py`). `armlab/sim/generate.py` makes
one episode from one seed: scene, plan (`armlab/sim/expert.py`), physics at 60 Hz with the action chain
of the worker, then the gates, and only then the pictures. It never uses the worker or real time. The
object's position stays out of the dataset. The job asks the local agent about once a second and pauses
while an arm is connected, so that it takes no processor time from the control loop. It ends itself when
cancelled (`Context.stop_when_asked`, `Stopped`) to close the dataset; other jobs are ended at once.

## Recording

`record_start` creates a LeRobot v3 dataset under `datasets.write_root/<name>`. Episodes are
user-paced (countdown, record, reset). During recording the worker reads joint positions from the
bus and the newest camera frame (a frame reused twice is counted in `camera_dup_frames`). A
sidecar `meta/armlab.json` stores calibration hashes and versions.

A parquet file is unreadable until its footer is written, and LeRobot writes footers only when a
session ends, appending several episodes to the same files. arm-lab therefore saves each episode
into its own data, metadata and video files (through LeRobot's size-based file rotation), closes
the parquet files and flushes them to the disk, all on the background save thread. The cost is
one set of files per episode. `armlab/datasets_tools.py` repairs what a crash leaves behind; the
LeRobot internals involved are in `lerobot_compat.py` and are tested by killing the writer
process (`tests/test_lerobot_durability.py`).
