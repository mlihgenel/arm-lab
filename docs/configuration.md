# Configuration

## Files and folders

Nothing depends on the current directory. Each folder comes from an environment variable, then
the XDG variable, then the default of your operating system. macOS uses the same folders as
Linux.

| Folder | Environment variable | XDG fallback | Default (Linux, macOS) | Default (Windows) | Contents |
|---|---|---|---|---|---|
| Config | `ARMLAB_CONFIG_DIR` | `$XDG_CONFIG_HOME/armlab` | `~/.config/armlab` | `%APPDATA%\armlab` | `config.yaml`, `safety.yaml`, `remotes.yaml`, `targets.yaml`, `training.yaml`, `devices/` |
| Data | `ARMLAB_DATA_DIR` | `$XDG_DATA_HOME/armlab` | `~/.local/share/armlab` | `%LOCALAPPDATA%\armlab` | `datasets/`, `scenes/` |
| State | `ARMLAB_STATE_DIR` | `$XDG_STATE_HOME/armlab` | `~/.local/state/armlab` | `%LOCALAPPDATA%\armlab` | `logs/`, `jobs/` (background job records), `training/` (trainings of this computer, and those found on Hugging Face), the pid file of a background agent, `panel-<port>.key` (the local key `armlab panel` uses) |

`armlab doctor` prints the folders in use.

| File | Purpose |
|---|---|
| `<config>/config.yaml` | Global settings (`default_device`) |
| `<config>/safety.yaml` | Safety limits; overrides the built-in defaults field by field |
| `<config>/remotes.yaml` | Per-host settings for `armlab connect` |
| `<config>/targets.yaml` | Computers `armlab send --to` copies to over SSH |
| `<config>/training.yaml` | `max_job_usd`: the most one paid training may cost, in US dollars and without storage (default 5; editable in **Settings → Training**) |
| `<config>/devices/<name>.yaml` | One device file per arm pair (preview, recording rate and dataset folders are editable live in **Settings** while disconnected, idle or in teleop; `record.streaming_encode` applies after reconnecting; a `.bak-*` backup is saved first) |
| `<config>/devices/<name>.rest.yaml` | The saved rest pose of that device |
| `<data>/datasets/<name>/` | Recorded datasets (default `datasets.write_root`) |
| `<data>/scenes/<name>.yaml` | [Scenes of your own](#scenes-of-your-own) for the simulation |
| `<state>/logs/` | Agent logs |

The rest pose is saved next to the device file. The built-in `mock` device keeps its rest pose in
`<config>/devices/`.

## Choosing a device

`--device` accepts a name or a path. `armlab devices` lists what is available.

1. A value ending in `.yaml`/`.yml` or containing `/` is a file path.
2. Otherwise it is a name: `<config>/devices/<name>.yaml`, or the built-in `mock` or `sim`. A file of the
   same name in your folder hides the built-in one.
3. With no `--device`: `default_device` from `config.yaml`; else the only device in
   `<config>/devices/`. With none or several (and no default) the command fails and lists the
   choices.

```yaml
# <config>/config.yaml
default_device: so101
```

## Simulation profiles

Use `--sim` to derive a virtual follower from a configured device without changing its YAML.
The leader, loop, dataset folder and the names, sizes and frame rates of up to two cameras are kept.
The follower uses `robot.type: sim`, `robot.port: sim://follower` and a separate calibration id.
The cameras get `type: sim` and one of two views: `path: sim://gripper` is the camera on the gripper,
`path: sim://scene` sees the whole table. The first camera is the one on the gripper, unless only the
second one's name contains `wrist`, `gripper` or `hand`. A third camera is not simulated. With two
cameras every simulated episode has both, also those of `armlab sim generate`.
A real leader needs a USB serial number or a stable `/dev/serial/by-id/` port. A shared follower
and leader port or USB serial is refused. A simulation profile has its own rest pose file.
The built-in `sim` profile uses a mock leader, which stays still, and needs no physical devices. To move
the simulated arm with your own leader arm, use `--sim` with your device.

### Scenes of your own

A scene is a file `<data>/scenes/<name>.yaml` (`<name>`: up to 40 of `a-z`, `0-9` and `-`). It is in the
list of the Operate, Record and Run pages after you disconnect, and `armlab start --sim --scene <name>`
starts with it. The file is read when the scene is chosen and again when the arm connects: changing it
does not touch a simulation that is running.

```yaml
version: 1
title: Tidy desk
look: studio
table: {size: [0.9, 0.9], material: oak}
objects:
  - id: block
    shape: box
    size: [0.03, 0.03, 0.03]
    mass: 0.02
    color: "#ff5f12"
    start: {x: [0.13, 0.26], y: [-0.13, 0.06], turn: [-180, 180]}
  - id: mug
    shape: cylinder
    size: [0.07, 0.07, 0.09]
    mass: 0.2
    color: "#3f9f8c"
    start: {x: 0.30, y: -0.12, turn: 0}
containers:
  - {id: tray, shape: bin, inner: [0.10, 0.10], height: 0.045, at: [0.18, 0.17], turn: 0, color: "#7889a3"}
task: {put: block, in: tray, text: "Put the block in the tray"}
cameras:
  scene: {from: behind}
```

- Lengths are in metres, turns in degrees and masses in kilograms. The arm stands at `x: 0, y: 0`, `x`
  points away from it and `y` to its left; the top of the table is at height 0.
- `objects` can move. `shape` is `box`, `cylinder` (standing), `sphere`, `cone`, `wedge` (a ramp, high at
  the end away from +x), `triangle` (lying, its tip at +x), `pencil` or `custom` (see below); `size` is the
  whole length along x, y and z. `start` is where the middle lies when an episode begins: a number, or
  `[from, to]` for a new place in every episode. Things never begin touching each other or a container.
- An object with `fixed: true` is in the way: it stays where it is, needs one place and cannot be the one
  in `task`. Fixed objects may touch each other and the containers, so a fence can be put together.
- `containers` stay where they are. `shape` is `bin`, `tray` (low) or `cup` (round); `inner` is the
  room inside.
- `task` names one object and the container it belongs in. The episode is a success when the object lies
  on the bottom of the container, let go and still. `text` is suggested as the task of a recording.
- `cameras.scene` is what a second camera sees: `from: behind`, `side` or `top`, or a place of its own
  with `pos`, `target` and `fov`.
- `size`, `mass`, `color`, `table`, `look`, `cameras` and `turn` can be left out. A scene has at
  most 20 objects and 20 containers.
- `look` is the light: `studio` (bright and even), `workshop` (a lamp on one side) or `dusk` (low and
  warm). The `material` of the table is `oak`, `white`, `felt` or `steel`; `color: "#41566b"` in `table`
  gives it a plain colour instead. All of it is in the recorded pictures, so a model sees it: datasets with
  different looks can be merged, with a warning. The 3D view of the panel shows a scene in its light, but a
  plain `studio` scene in the light of the panel.

**Objects made of parts.** `shape: custom` has `parts` instead of `size`: a hammer, a key, a letter. The
parts are one stiff object, up to 32 in an object and 160 in a scene.

```yaml
  - id: key
    shape: custom
    parts:
      - {shape: ring, size: [0.03, 0.03, 0.012], wall: 0.006}
      - {shape: box, size: [0.045, 0.008, 0.012], at: [0.036, 0, 0]}
      - {shape: box, size: [0.006, 0.012, 0.012], at: [0.052, 0.008, 0]}
    mass: 0.02
    color: "#c9a227"
    start: {x: 0.31, y: 0.05, turn: 40}
```

- The shape of a part is `box`, `cylinder`, `sphere`, `cone`, `wedge`, `triangle` or `ring` (with `wall`,
  how thick it is). `at` is the middle of the part, measured from any point that is the same for all;
  `turn` is in degrees about x, then y, then z. A part can have a `color` of its own.
- The whole object is 3 mm to 30 cm along each side. The simulated gripper does not get hold of things that
  lie lower than about 8 mm.

**Light of your own.** `light` changes the light of the look; what is left out stays as in the look.

```yaml
light:
  level: 0.8
  around: 0.4
  background: ["#dfe3e8", "#8f949c"]
  sources:
    - {from: [0.25, -0.5, 0.7], to: [0.2, 0, 0], width: 60, level: 1, color: "#fff1dc"}
    - {from: [0.5, 0.6, 0.9], width: 90, level: 0.6, shadow: false, enabled: false}
```

- `level` (0.1 to 2) is for everything, `around` (0 to 2) for the light from all sides; 1 is as in
  `studio`. `background` is what is behind the table, above and below.
- `sources` are up to four lamps. A lamp hangs at `from`, shines at `to` and lights a circle, `width`
  degrees wide (5 to 120). `level` (0 to 2), `color` and `shadow` are its own. `enabled: false` switches it
  off and keeps it in the file.

The **Scenes** page makes a scene in three steps, lists the scenes, copies them and moves them to the trash
(`scenes/.trash`). **Edit** opens a scene in the
editor: things are dragged on the table in steps of 5 mm, or their place is typed in centimetres; what is
not saved stays in the browser. The grey arc is about as far as the arm reaches.
**Use** and **Try it** also work while the simulated arm is connected: it lets go, gets the scene and connects
again. **Check** tries a scene in a simulation of its own: is there room for everything, does
it stay in place, does the arm reach it, can the gripper lift it, does it fit in the container. It also
says from how much of the start area the gripper camera, as it is turned now, does not see the object when
an episode begins: the simulated arm keeps no episodes from there. That stops nothing. Record has
a scene checked that nobody has checked yet, and does not start in one that fails. The simulated motors are
stronger than the real ones: a check does not say whether the real arm can lift that weight.

A dataset keeps a copy of the scene it was recorded in. Once the scene has changed, more than its title or
text, episodes cannot be added to that dataset: record a new one, or copy the file under another name first.

## Device file

`armlab setup` writes a commented file. [examples/devices/so101.yaml](../examples/devices/so101.yaml)
is a full example. Unknown keys are rejected, so typos show up as errors. A leading `~` in paths
is expanded.

### Top level

| Key | Type | Default | Meaning |
|---|---|---|---|
| `name` | string | required | Device name shown in the panel |
| `robot` | arm | required | The follower arm |
| `teleop` | arm | required | The leader arm |
| `calibration_dir` | path | LeRobot's default | Folder with LeRobot calibration files |
| `cameras` | map name to camera | none | Cameras; the first is previewed, all of them are recorded |
| `loop`, `preview`, `record`, `datasets`, `server` | sections | see below | |

### `robot` and `teleop` (arm)

| Key | Type | Default | Meaning |
|---|---|---|---|
| `type` | string | required | `so101_follower` / `so101_leader` (or `mock`, `sim` for follower only) |
| `id` | string | required | Calibration id: the file name (without `.json`) in LeRobot's calibration folder |
| `port` | string | required | Serial port: `/dev/serial/by-id/...` on Linux, `/dev/tty.usbmodem...` on macOS, `COM4` on Windows. `armlab setup` lists them |
| `expected_voltage` | [low, high] | required | Plausible supply voltage in volts, `low < high`. A reading outside it is reported as swapped ports. Follower about 12 V, leader about 5 V |
| `max_relative_target` | number or null | null | Largest change of a joint per control tick (degrees; gripper 0 to 100); limits sudden jumps |
| `disable_torque_on_disconnect` | bool | true | Release the motors when disconnecting |
| `usb_serial` | string or null | null | Serial number of the arm's USB adapter (`armlab setup` records it). When set, connecting refuses a port that now leads to another adapter, such as the other arm after the cables were swapped |

Calibration files are looked up in `<calibration_dir>/robots/so_follower/<id>.json` and
`<calibration_dir>/teleoperators/so_leader/<id>.json`.

Validation: `/dev/ttyACM<N>` and `/dev/ttyUSB<N>` are rejected for real arms because they change
when cables are replugged; use `ls -l /dev/serial/by-id/`. They are accepted with `usb_serial`
(for example in a container without the by-id links), because a swap is then caught at connect.
On macOS and Windows the port name can also change when an adapter moves to another USB socket:
keep `usb_serial` set there.

### `cameras.<name>`

| Key | Type | Default | Meaning |
|---|---|---|---|
| `type` | string | `opencv` | `opencv`, `mock` or `sim` |
| `path` | string | required | Device path (`/dev/v4l/by-id/...` on Linux) or an index such as `"0"` (macOS and Windows have only indexes; `0` is the first camera) |
| `width`, `height` | int | 640, 480 | Capture size |
| `fps` | int | 30 | Capture rate |
| `fourcc` | string | none | Pixel format such as `YUYV` or `MJPG`, only if the camera needs it |

Name each camera in lowercase letters, digits and `_` (`front`, `wrist`): the name becomes the
dataset feature `observation.images.<name>`. The first one is the primary camera: the panel
previews it and the legacy `camera` status describes it. Every camera is recorded and watched by
name (`status.cameras`). `armlab setup` takes the cameras as `--camera front=PATH --camera
wrist=1 [--camera-size 640x480] [--camera-fps 30]`, refuses a name or a camera used twice, and on
Linux replaces a plain `/dev/videoN` by its `/dev/v4l/by-id` link, which survives a reboot. Setup
only lists and checks names: it never opens a camera, so the macOS and Windows camera permission
is asked when the panel first previews or records.

Continuing a dataset (`append`) is refused before the session opens when its cameras, their
height x width x channels or their type differ from the device file, or when the dataset's camera
information cannot be read. LeRobot's own check, with the axis names, still runs when the dataset
is opened. On macOS and Windows a camera is an index (`0`); on Linux `0`, `/dev/video0` and the
by-id link to it are one camera, and `setup` refuses to list it twice.

### `loop`

| Key | Default | Meaning |
|---|---|---|
| `teleop_hz` | 60 | Control rate in teleoperation |
| `record_hz` | 30 | Dataset frame rate (the dataset's fps) |
| `idle_hz` | 10 | Rate while connected and idle |
| `health_every_n` | 30 | Read voltage and temperature every N ticks |

`record_hz` must be a whole number that divides `teleop_hz` (with 60: 60, 30, 20, 15, ...), because a
frame is taken every `teleop_hz / record_hz`th tick.

### `preview`

| Key | Default | Meaning |
|---|---|---|
| `width` | 320 | JPEG width; the panel can switch 320/640 live. At least 640 in a simulation |
| `quality` | 70 | JPEG quality. At least 90 in a simulation |
| `fps` | 30 | Upper limit of the preview rate (greater than 0) |
| `during_recording` | `normal` | `off`, `low` or `normal` |

### `record`

| Key | Default | Meaning |
|---|---|---|
| `vcodec` | `h264` | Video codec |
| `batch_encoding_size` | 1 | Episodes encoded together. Values above 1 are ignored with a warning; each episode is encoded in the background |
| `image_writer_threads_per_camera` | 4 | Threads that write frames to disk |
| `streaming_encode` | `false` | Encode RGB H.264 video in the background while recording |

With `record.streaming_encode: true`, LeRobot-backed recordings encode H.264 RGB camera frames
directly from memory into temporary MP4 files. This can reduce the wait at the end of an episode.
Other codecs use the standard PNG-based recording path. Both supported LeRobot lines can read
and continue the resulting datasets as usual.

Streaming uses up to 30 queued frames per camera, with a combined 64 MiB budget for raw frame
copies. The encoder and other recording data use additional memory. Each camera encodes on a
background thread, so CPU use during recording can increase, especially with multiple cameras.
If a queue fills or encoding fails, the agent requests a hold and discards the affected episode.
If the hold fails, the emergency stop is latched.
Set `record.streaming_encode: false` in the device file and restart the agent between recording
sessions to return to the standard PNG-based path.

### `datasets`

| Key | Default | Meaning |
|---|---|---|
| `write_root` | `<data>/datasets` | Where new datasets are created |
| `read_roots` | `[]` | More folders whose datasets are listed (read-only) in the panel |

### `server`

| Key | Default | Meaning |
|---|---|---|
| `host` | `127.0.0.1` | Must be `127.0.0.1` or `localhost` (IPv4 loopback: `armlab stop` and tunnels use it). Anything else is rejected |
| `port` | 8000 | Overridden by `--port` |

The panel is loopback-only and opens through a paired browser session. Use an SSH tunnel to reach it
from another computer ([remote.md](remote.md)).

## `safety.yaml`

Used from `<config>/safety.yaml` if present, else the built-in defaults; override with
`--safety <file>`. Only the keys you give change, except that a `voltage_v` section has to name
both arms and both thresholds. Values are checked for sense (positive, finite, `warn` on the right
side of `stop`), not against a physical limit: the limits are yours to choose. See [examples/safety.yaml](../examples/safety.yaml).

| Key | Default | Meaning |
|---|---|---|
| `estop_mode` | `hold` | `hold`: keep torque on and hold position. `torque_off`: release the motors (the arm may fall) |
| `joint_margin_deg` | 3 | Margin subtracted from the calibrated joint limits (0 to 45) |
| `temperature_c.warn` / `.stop` | 65 / 70 | Servo temperature warning and stop (`warn` below `stop`) |
| `voltage_v.follower.warn` / `.stop` | 11.0 / 10.5 | Follower supply voltage (`warn` above `stop`) |
| `voltage_v.leader.warn` / `.stop` | 4.6 / 4.3 | Leader supply voltage |
| `confirm_readings` | 3 | A stop-level reading must repeat this many times in a row (readings are about 0.5 s apart; 1 to 20) |
| `max_temp_rate_c_per_s` | 15 | Faster temperature changes are logged as suspicious readings |
| `worker_tick_timeout_ms` | 500 | Control loop silent for this long counts as a lost link (more than 0 and at most 10000) |
| `client_ping_timeout_s` | 5 | No browser ping for this long counts as a gone client (more than 0, at most 600) |
| `approach_speed` | 40 | Degrees per second when the follower moves to the leader's pose |
| `approach_max_s` | 3.0 | Longest approach move (more than 0, at most 60) |
| `rest_speed` | 30 | Speed of rest-pose and park moves |
| `rest_max_s` | 4.0 | Longest rest-pose or park move (more than 0, at most 60) |
| `policy_max_speed` | 150 | Degrees per second no joint exceeds while a trained model drives the arm or an episode is replayed |

## `remotes.yaml`

Optional settings per SSH host, keyed by the name you pass to `armlab connect`
([remote.md](remote.md)). Every key is optional.

```yaml
# <config>/remotes.yaml
my-jetson:
  ssh: user@jetson.local             # default: the name itself (an ~/.ssh/config alias)
  activate: conda activate lerobot   # run before armlab on the remote side
  device: so101                      # device on the remote computer
  port: 8000                         # agent port on the remote
```

## Environment variables

| Variable | Effect |
|---|---|
| `ARMLAB_CONFIG_DIR`, `ARMLAB_DATA_DIR`, `ARMLAB_STATE_DIR` | Override the three folders |
| `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME` | Base folders when the variables above are not set |
| `HF_HOME`, `HF_LEROBOT_CALIBRATION` | Where LeRobot keeps calibration files; used by `armlab setup` to propose `calibration_dir`, and copied into the systemd unit |
