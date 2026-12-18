# Changelog

## 0.1.0 (unreleased)

First release as arm-lab.

- One flow from install to teleop: `armlab open` shows a device list the first time and goes straight
  to the last device after that (`--choose` for the list). Without a device file the panel opens with
  the setup window in front; Save closes it and the same page goes on, with the arms disconnected.
  Settings has **Re-run setup** and **Change device**. `armlab start` and `armlab connect` also open
  setup when there is no device file. An emergency stop pressed while the agent switches is kept.
- A device whose USB cable was pulled, or whose camera closed late, can be set up or opened again
  without restarting the agent.
- Setup in the browser: `armlab setup --web` serves a panel with no arm (Ports → Cameras → Calibration →
  Save). A port is found by pulling its USB cable, a camera is opened only when you press Preview, and
  the page writes the same device file as the terminal setup. It never replaces an existing device.
  `--mock` pretends ports and cameras. `armlab connect HOST --setup` runs it on another computer
  (an Orin) and opens it here, so the ports and cameras found are the ones that computer has.

- Safety: a Stop that cannot hold the arm latches the emergency stop (torque stays on) and says so,
  and an emergency stop that did not reach the arm no longer answers "confirmed". A slow command
  while the arm moves counts as a control gap. Connecting or unlocking refuses an arm that is still
  too hot. A bus hiccup whose hold also fails latches the emergency stop (torque on) instead of
  following on. A NaN joint value is refused instead of driving the arm to its lower limit. Safety
  settings are checked for sense (non-positive, non-finite or inconsistent values such as a
  `warn` threshold past `stop` are rejected); temperature and voltage limits are not bounded
  physically.
- Security: the panel limits browsers, tabs and request bodies, `armlab stop` verifies the process
  before it signals it, SSH calls refuse unknown or changed host keys, ports and Hub repository ids
  are validated, and dataset names are compared ignoring case on every platform.
- Data: deleting a dataset and opening it for recording hold the same name lock, so neither can
  slip in while the other runs (also `armlab dataset delete`, `repair` and `validate`, which ask the
  agent again with the lock held), a job record that cannot be parsed still keeps its dataset busy,
  a slow dataset preparation no longer counts as a late motion start, and the control thread no longer reads job files, a dataset being opened for recording is
  refused to jobs, deletes and a second recording, a failed start removes a folder only when it
  holds nothing but a new dataset's metadata, a runner whose process list
  cannot be read is kept alive instead of being marked lost, repair rewrites files through a synced
  temporary file, and an odd sidecar no longer empties the dataset list.
- Performance: the camera preview is encoded only while somebody watches the stream (agent CPU on a
  quiet panel 20-28 % to 2 % of one core: Apple M1, mock device, teleop, measured in-process), `tick_p99_ms` now includes publishing, and the two HTTP
  middlewares are plain ASGI. Added `armlab benchmark` (read-only tick ring + `/api/benchmark/samples`,
  phase-by-phase JSON reports, `--attach`, `--compare`, isolated mock default). Staggered periodic
  health reads one arm per health tick (preserving per-arm cadence and deferring past recording
  observe ticks) and limited display-only follower position reads to the publish cadence.
  Added opt-in `record.streaming_encode` for H.264 RGB recording on both LeRobot lines. Bounded
  background encoding sends frames from memory to MP4 during the episode, reducing end-of-episode
  work while preserving durable per-episode files and safe encoder failure handling.
- CLI: a busy dataset is exit code 2 everywhere, errors are `error:` messages instead of tracebacks,
  `setup` refuses names no command could find, and `connect` accepts `.yml` device files.
  The unused failure hints `camera_lost`, `joint_limit` and `overcurrent` are removed.
  On Windows, starting a background agent from a Python virtual environment records the actual
  interpreter's process ID while retaining the environment, so startup and verified shutdown work.
- Panel: confirm boxes and the dataset drawer take the keyboard focus and give it back; recording
  shortcuts do not fire while the focus is in them.

- SSH install hardening: a file approved for removal is compared by content again at install time,
  an archive that ends early is refused (file list with sizes as its last member), a failed cleanup
  after the new copy is live no longer reports a failed transfer, and a signal while the local-only
  folders move can no longer delete one of them. A slow destination is a clear error, not a crash.
- Camera frame lock waits are bounded (10 ms), so a stuck capture cannot delay an emergency stop.
- Panel: every error code and failure hint has a user message, repeated errors are counted, and a
  failed Stop or E-STOP stays on screen until dismissed.
- `host.temp_c` in the status snapshot: the hottest processor sensor (CPU/SoC/GPU, Linux sysfs, `null`
  elsewhere), read at most every 5 s outside the control tick.
- `armlab setup` takes several named cameras (`--camera front=PATH --camera wrist=1`, `--camera-size`,
  `--camera-fps`), refuses duplicates, prefers stable Linux paths and never opens a camera.
  Continuing a dataset checks its cameras and their size before the session opens.
- `armlab setup` refuses to give one serial port to both arms, even when it is written two ways
  (`COM4`/`com4`, `/dev/cu.*`/`/dev/tty.*`, a by-id link), and checks the USB serial number again
  when a port is re-plugged or before the device file is written.
- On real arms every camera in the device file is now opened and closed with the arms (before,
  only the first one was), and one that does not open is named. An episode finished by hand after a
  camera was lost is discarded too. Mock faults can target one camera: `camera_stall:wrist`.
- Every camera in the device file is tracked by name. A second camera that stops is named in the
  warning and in the discarded episode's message, no episode starts without it, and the panel
  lists each camera's state.
- The panel names the device and the computer it runs on (`mock @ my-laptop`) in the sidebar, the
  tab title and Settings, so a local demo and a robot behind an SSH tunnel can be told apart.
- `armlab open` chooses between this computer, a remote device and the demo. It reuses a
  running agent for the same device. Only picking another device on the list stops one, and only
  when its arms are disconnected and nothing is being recorded.
- `armlab doctor --json` prints the checks as data with stable ids, and `doctor` now also checks
  that the config, data and state folders can be written.
- The local and SSH panels pair through one-time links. One tab takes control at a time, and
  paired viewers can still send an emergency stop.
- Dataset actions now stay on the selected folder when different roots contain the same name.
  Ambiguous name-only requests are refused. Queued jobs recheck the source directory before use.
- The panel has a logo: the SO-101 arm stands behind the M of ARM and over the L of LAB, with a
  version for the light and one for the dark theme, and a favicon. The arm is rendered from the
  SO-ARM100 model (Apache-2.0, see `assets/so101/LICENSE`).
- Datasets can be copied to another computer over SSH (`targets.yaml`, `armlab send --to`,
  `armlab targets check`), verified after the copy.
- Datasets can be uploaded to the Hugging Face Hub from the panel or with `armlab send --hub`,
  private by default, using the login saved on that computer. Datasets from older versions and
  from read-only folders can be sent too.
- Background jobs run in their own processes (Jobs page, `armlab jobs`).
- Episodes can be deleted from a recorded dataset; the original goes to the trash.
- Recording can be continued into an existing dataset, if the frame rate, robot, cameras and
  calibration still match.
- Datasets can be deleted from the panel or with `armlab dataset delete`. They go to a trash
  folder; `restore` brings them back and `empty-trash` removes them for good.
- An episode no longer starts without enough free disk space, and a camera frame that could not
  be written fails the save instead of producing a video shorter than the episode.
- Each episode gets quality statistics (frames, reused camera frames, late control ticks), shown
  in the panel and kept in the dataset.
- Every dataset is checked when it closes; `armlab dataset validate` does it on demand.
- Saved episodes now survive a power cut, a crash or a killed agent: each one is written to its
  own files and flushed to the disk at once. Before, the whole session was lost.
- `armlab dataset repair` removes what an interrupted save left behind (nothing is deleted), and
  the agent does it itself after a failed save. `armlab dataset list` shows the datasets.
- Stopping the agent now waits up to 5 minutes for a running save (before: 1 minute). Reinstall
  the systemd service, if you use it, to get the longer stop timeout.
- A camera that stops delivering frames is reopened automatically in the background, while
  teleoperation goes on.
- Fixed: LeRobot refuses to send a goal while a camera is closed, so a camera that failed to open
  (or to reopen) would have stopped the arm with an error. Goals now need only the motor bus.
- The panel page has a Content-Security-Policy (own files only, no framing).
- A 3D view of the arm (follower, with the leader as a ghost) drawn in the browser; the 2D drawing
  remains when WebGL is not available.
- The panel is organised in pages (Control, Record, Datasets, Jobs, Health, Settings) with a
  sidebar and a top bar that keeps the emergency stop on every page. It has light and dark themes.
- When the browser is gone for more than 10 seconds, the episode being recorded is discarded
  instead of running to its end (up to 10 minutes) with nobody watching.
- A camera that stops during a recording now costs only the running episode: the session stays
  open, **Reconnect camera** works between episodes, and a new episode waits for frames. Before,
  the whole session ended in an error.
- Fixed: the recorded action is now the goal actually sent to the follower (after
  `max_relative_target`), and each observation is read before that command, as in LeRobot's
  own recorder.
- Fixed: with a `loop.record_hz` that does not divide `loop.teleop_hz` (such as 25 with 60) the
  dataset was labelled with a frame rate it was not recorded at. Such a device file is now
  rejected with the usable values.
- Fixed (LeRobot 0.4 line): the frames of a discarded or re-recorded take stayed on disk and
  could be appended to the next take's video. Check datasets recorded on that line after using
  re-record: a video with more frames than the episode is affected.
- Safety: the emergency stop and safety trips now latch (ESTOP / ERROR) and hold the arm before
  the recording is cleaned up. Before, a failing dataset call (a full disk) could leave the state
  at recording with the follower still following the leader. An internal error can no longer
  stop the control thread.
- Safety: a fault that persists in ERROR or ESTOP (such as low voltage) no longer re-holds the
  arm at every health check, which let it creep down.
- Safety: a single failed bus read no longer releases the arm. It is held, and released only
  when the error repeats (3 times within 0.5 s) or the USB adapter is gone.
- Safety: in `estop_mode: torque_off` the torque is cut even when the hold failed; a stop or
  emergency stop during shutdown ends the exit park; an emergency stop is handled between queued
  commands; requests still waiting at shutdown are answered.
- Writing calibration to the follower turns its torque off first (motor settings need it), so
  the arm goes limp; the agent then reconnects.
- Serial ports are listed off the control loop and cached for 3 s (slow on Windows).
- The panel shows whether the agent confirmed an emergency stop, sends an unconfirmed one again,
  and shows the real reason when a command is refused. The status timeout is now 6 s (was 2 s,
  shorter than the agent's own); the panel and the agent log why a connection closed.
- Space triggers the emergency stop outside text fields, including on buttons and lists.
- `armlab connect` checks the local port before it starts the remote agent, exits cleanly on
  Ctrl-C and refuses an ssh host that starts with `-`.
- Fixed: sending a dataset name with shell characters over SSH ran them on the other machine.
  Names are now checked and quoted.
- Fixed: after deleting episodes, sending or uploading again left the old files at the
  destination, so training would read deleted episodes. The copy now matches the dataset, and
  the check after an SSH copy also reports extra files.
- Fixed: a queued job could start during a recording; a job record whose process id was reused
  could block the queue; `armlab send` did not lock the dataset; a failed final rename in
  Delete episodes could hide the dataset; a successful transfer from a read-only folder was
  reported as failed. Job logs on disk now hide Hugging Face tokens.
- Fixed: a dataset folder that is a symlink broke the dataset list; a session without episodes
  left an empty dataset marked complete; a failed dataset creation left a half-made folder; the
  agent's own repair record was overwritten; continuing a dataset took its episode count from
  arm-lab's record instead of LeRobot's.
- Episodes with several cameras are encoded one camera after the other, not in a process pool
  that lost the encoder settings.
- The `lerobot` extra is limited to Python below 3.14, where no LeRobot line runs.
- Fixed: the software joint limits were built on a ±100 scale while joint values are degrees.
  Joints with a wide range (such as wrist roll) were cut off near ±97°, and `joint_margin_deg`
  had no effect on narrower joints (the servos' own limits still applied). Wide joints can now
  turn further, and the margin applies to every joint.

- Web panel and agent for LeRobot SO-101 arms: teleoperation, user-paced LeRobot v3 dataset
  recording, live camera preview with selectable rate and size, health and calibration checks,
  emergency stop, rest pose and park.
- `armlab` command: `setup`, `doctor`, `devices`, `serve`, `start/stop/restart/status/logs`,
  `connect` (run the agent on an edge device over SSH) and an optional `service`.
- Files in XDG folders (`~/.config/armlab`, `~/.local/share/armlab`, `~/.local/state/armlab`);
  built-in mock device; LeRobot is loaded only on the first connect.
- Datasets recorded with the earlier private version (sidecar `meta/robotlab.json`) are still
  listed with their metadata.
- Two LeRobot lines: 0.7.x on Python 3.12–3.13 and 0.4.x (0.4.4+) on Python 3.10–3.11 (for
  JetPack 6). `arm-lab[lerobot]` picks the line from the Python version; `armlab doctor` and the
  first connect explain an unsupported combination. Python 3.12 is the recommended version.
- LeRobot 0.7 support: the differences from 0.4 (motor bus port, dataset helpers, video encoder
  settings, episode writer) live in `armlab/hw/lerobot_compat.py`. On 0.7 the h264 settings are
  passed to LeRobot directly instead of patching its encoder.
- Fixed: recording with the LeRobot 0.4.4 release failed with an unexpected `encoder_threads`
  argument (only a LeRobot source checkout from February 2026 worked).
- `armlab stop` asks the agent to shut down over its local API (a token from `armlab start`
  guards the request), so the arm is parked and the dataset closed on Windows too; SIGTERM is
  the fallback on Linux and macOS. Platform differences (process checks, detaching, port checks)
  live in `armlab/oscompat.py`; files and logs are written as UTF-8 on every OS.
- Loop timing on Windows: the agent asks for 1 ms timer resolution while it runs, and the worker,
  preview and cameras share `time.perf_counter()` (before Python 3.13, Windows' `time.monotonic()`
  advances in 15.6 ms steps, about a whole 60 Hz period). Dataset save threads run at lower
  priority on every OS (macOS: utility QoS class, Windows: below-normal thread priority).
- Serial ports are found on Windows (COM ports), and macOS CH340 adapters are no longer missed;
  Bluetooth and other non-USB ports are left out. `armlab setup` records each USB adapter's
  serial number (`usb_serial`), and connecting refuses an arm whose port now leads to the other
  adapter (swapped cables). The panel and `doctor` see an unplugged COM port; `doctor` also
  reports swapped cables. Linux cameras without a by-id link are found by path.
- Windows keeps settings in `%APPDATA%\armlab` and datasets and logs in `%LOCALAPPDATA%\armlab`
  (Linux and macOS are unchanged). Rest poses and dataset metadata are written atomically, with
  a short retry when Windows briefly locks the file. Fixed the uninstall command in the docs
  (`pip uninstall arm-lab`).
- Security: the agent refuses requests from other web pages. Before, a site open in the same
  browser could send commands to a running agent (a cross-site "simple" POST, or DNS
  rebinding), for example to connect the arms or start teleoperation. Requests must now name a
  loopback host, and state-changing requests and the status WebSocket must come from the
  panel's own origin when the client sends one (docs/protocol.md). Responses also carry
  `Cross-Origin-Resource-Policy: same-origin`, so other sites cannot show the camera stream.
- Docs: notes per operating system (Linux, macOS, Windows, Jetson and Raspberry Pi), which
  Python to use, and a first-run checklist for real arms.
- Licensed under the Apache License 2.0 (`LICENSE`, `NOTICE`); the bundled Alpine.js keeps its
  MIT license next to it.
- Fixed: stopping the agent with a signal (SIGTERM from `armlab stop`'s fallback, a systemd
  stop, `kill`) did not park the arm or release the torque, so the follower stayed locked in
  place. uvicorn re-raised the signal after shutting down, which killed the process before the
  worker's cleanup ran; the agent now handles the signal and finishes its shutdown.
- Fixed: pressing the emergency stop repeatedly lowered the follower step by step. Each press
  made the present position, which sags a little under gravity, the new hold goal. Once the
  arm is latched (ESTOP, ERROR) a repeated press no longer changes the goal.
