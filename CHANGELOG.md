# Changelog

All notable changes to `arm-lab` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/) (see [docs/releasing.md](docs/releasing.md)).

## Unreleased

### Added

- A first look at the new panel at `/next`, linked from the sidebar as **New panel**. Its **Operate** page drives the real and the simulated arm in one place: a large 3D view or camera, the others as small live pictures or in a grid, in the simulation the table and its objects drawn in 3D as they move, a 3D view that you turn, slide and zoom with the mouse, a finger or the keyboard, joint values, what is not ready, and **Disconnect** always in view, and switches between the real and the simulated arm in one step: the real arm goes to its rest pose, lets go, and the simulation connects. The real arm never connects by itself. Its **Record** page records new datasets or adds to one, from the buttons or the keyboard: a countdown and clock large enough to read from the arm, **Rehearse** to try the length without recording, every episode played back before it is saved, to keep it or record it again, with what is wrong with it, and a recording that goes on when you open another page. Its **Run** page runs a trained model from the same place: one button for the next step, the time in the picture, and the question whether it worked. An **evaluation round** there gives one to four models the same tries in a mixed order, hides which model is which if you want, and reports the success rate with its likely range, the reasons for failures, and whether the difference between two models can be trusted; in the simulation **Run all** does the tries one after the other. Tries of the real and the simulated arm are counted apart. Its **Datasets** page sums up what you have (episodes, length, disk, real and simulated, tasks), says after two clicks whether datasets can be trained together, and holds everything of the current page: adding, merging, sending, deleting episodes, replay and the trash. The **episode viewer** there plays a recorded episode of a dataset: every camera, the arm in 3D and a chart for each joint (command and measured) on one timeline, with what is wrong with the episode; it changes nothing. The other pages follow one by one; the panel at `/` stays as it is until then.
- Drive a simulated SO-101 follower with your leader arm on the new Simulation page (or with `armlab start --sim`), with the optional `arm-lab[sim]` packages. A table with a cube and a bin is shown from behind, from the side or from above, and **Reset scene** puts the cube in a new place without disconnecting. **Scene** (or `--scene pencil`) puts a pencil and a holder on the table instead.
- Record in simulation from the Record page: the cube gets a new place before every episode, the dataset has the structure of a real SO-101's and is marked **Sim**, and simulated and real episodes are never mixed in one dataset. The page shows whether the cube is in the bin, and **Keep only successful episodes** leaves out the episodes that end without it.
- A device with two cameras also has two in the simulation: the one on the gripper and one that sees the whole table. Both are shown, recorded and generated.
- Simulate your own scene: a YAML file in the data folder (`scenes/<name>.yaml`) says what is on the table, where it begins and what the task is. It is chosen like the built-in scenes or with `--scene <name>`; a mistake in the file is named with its field. A scene has at most 20 objects and 20 containers. It has a light (`studio`, `workshop`, `dusk`) with shadows and a table of oak, white, felt or steel; the built-in scenes look as before. Merging datasets whose scenes look different gives a warning. The Scenes page of the new panel lists, copies and checks scenes, and has an editor in which they are put together with the mouse or the keyboard, and a connected simulated arm can change its scene; nothing is recorded in a scene whose check says that the task cannot be done. Every dataset keeps the scene it was recorded in. See [docs/configuration.md](docs/configuration.md#scenes-of-your-own).
- Make simulated episodes without a person with `armlab sim generate`: a program does the task with places, look and physics that differ from episode to episode, and only episodes that pass every check are kept. Activity shows the progress.
- Replay a recorded episode on the simulated arm from the dataset's page: the arm gets the recorded goals again, with the cube where it was in a simulated episode. The real arm is never moved by a replay.
- Find issues by tab in Diagnostics and run installation checks under Computer.
- Edit preview, recording rate, dataset folders, trash and the per-training spending limit in Settings (with automatic backups and confirmation for raising the limit or emptying the trash); view SSH targets and safety thresholds read-only.
- Preview and import LeRobot v3.0 datasets from a folder or Hugging Face in the panel or with `armlab dataset import`.
- See the agent's Hugging Face account in Settings and review the account and visibility before uploading.
- Sign in to Hugging Face in Settings with a short code that you approve on huggingface.co, and sign out. The token never passes through the panel. With older clients the panel shows the command to run instead.
- A training that might outlast the Hugging Face login is refused before it costs anything.
- View local upload status in Datasets and check the Hub on request.
- Compute a SHA-256 digest of the transfer payload with `armlab dataset revision`.
- See whether datasets can be merged, and every reason why not, with `armlab dataset compare`. It changes nothing.
- Merge datasets into a new one on the Datasets page or with `armlab dataset merge`: the panel shows whether they fit together before it starts. The originals stay as they are, every episode keeps where it came from, and a model trained on real and simulated episodes starts where the real arm did.
- Record the exact Hub data commit and check the uploaded files at that revision.
- See and copy an upload's data commit in Datasets and Activity.
- Verify SSH copies by content and flag same-size changes in transfer previews.
- Train ACT on Hugging Face Jobs from an uploaded dataset, in the panel or with `armlab train`: the most it can cost is shown and approved first, and the model is checked on the Hub.
- Follow a training on its own page: a progress bar, its loss and L1 charts, the learning rate, how long it has run, about what it has cost, an estimate of the time left, and warnings when it will not finish within its time limit or its loss is no longer a number. `armlab train status` prints the same without the chart.
- See the models of your trainings on the Training page, also those started on another computer. Continue a training from its newest checkpoint, or train a model on other data; the result is a new model. In a terminal: `armlab train models` and `--from`.
- Run a trained model on the arm from the new Run page: it is downloaded once, the arm goes to where the recordings began, and Stop, the emergency stop and the health checks work as in teleop. Whether each try worked is kept with the model.
- See advisory motion warnings for still joints, an arm that did not follow, and duplicate episodes in recording and dataset checks.
- Warn in `armlab doctor` and setup when one arm's calibration file covers noticeably less of a joint than the other arm's file.

### Changed

- The simulated arm follows its goals as late as a real SO-101 (about 0.1 s). This makes it a new version of the scene: recordings made in the earlier one cannot be continued.
- The panel takes control by itself when it opens and no other tab has it. **Take control** is only needed when another tab had it.
- Start recording while teleop runs: the arm holds still while the dataset opens, then follows the leader again. When **Start recording** is closed, the reason is written under it.
- The Models and Jobs pages are now Training (your trainings, their models and one form for a new training) and Activity (uploads, copies and other background work, with progress bars). Old addresses lead to the new pages.
- The menu shows how many background tasks are waiting or running, and a notice tells when one ends while another page is open.
- The panel has a new look: larger text and buttons, menu icons, and whether this tab has control shown in the top bar on every page.
- Control fits one screen: one large button for the next step (Connect, then Start teleop) with Stop always beside it, and the camera's preview settings in a menu. A double click on Connect cannot start teleop.
- Datasets has a search and a filter, and one label per dataset. Each dataset has its own page with an overview, upload and copy, and edit; its main button is the next step, Upload or Train. Episodes to delete are chosen by clicking their numbers.
- A timing problem names its episode and what was measured, and the Edit tab marks it.
- Record shows what is missing with the button that solves it, enlarges camera and arm while recording, and says at the end how many episodes the dataset has.
- Setup is one window that fits the screen: each step says what is missing, the arms are shown as pictures, and an emergency stop is on every step.
- Calibration compares both arms with their files by itself, shows the joint you are moving in orange, and will not finish before every joint has moved.
- The device list marks the device used last, and starts with setup when there is no device yet. When a device cannot be opened, the list stays and offers to try again.

### Fixed

- A second camera that stops is reopened by itself, like the first one; before, it came back only after disconnecting the arms. While a recording is open it waits for your **Reopen**.
- The emergency stop and Stop work while the agent closes: the arm goes to its rest pose then, but the panel was already cut off. The arm is now also held before a recording is closed, instead of after it.
- A camera that hangs no longer holds up Disconnect.
- An emergency stop that the agent made by itself, because its control loop was held up, says so.
- The new panel shows the agent's warnings, such as a warm motor or a dataset with problems, on every page, and says when a stop saved the episode you were deciding about.
- The emergency stop works with any number of panel tabs open. With the camera shown in six tabs of one browser, the browser held the request back. Tabs in the background now let go of the camera, and at most four tabs of a browser show it.
- Job logs and `armlab send --hub` show the torchcodec traceback as one line too.
- A trained model that was deleted from the Hub is no longer checked again and again.
- The Training page asks every 30 seconds instead of every 5 while Hugging Face refuses or does not answer.
- The emergency stop button stays on the screen in narrow windows and with large text.

## 0.1.1 (2026-12-21)

### Fixed

- **First recording stall:** the agent now loads LeRobot's dataset libraries in the background when it starts, and Connect waits for them if needed, so the first recording no longer pauses the control loop for several seconds and reports "Hardware/worker not responding". A started agent holds a few hundred MB more even before Connect.
- **Stalls and log noise after loading LeRobot:** its objects are left out of Python's garbage collection (full collections paused every thread), and the torchcodec traceback is one line.
- **Web panel setup & drawer focus:** Ignore unchanged Alpine `$watch` re-evaluations (triggered by 10 Hz WebSocket status ticks) so focus is no longer stolen from text inputs such as Setup → Save `Device name` or the dataset drawer.
- **Setup USB port settle wait:** Poll briefly (up to 3 s on replug, 1.5 s on unplug) during browser USB port identification so slow OS USB-serial enumeration or Linux `/dev/serial/by-id` creation no longer requires a second click on `Cable is back`.

## 0.1.0 (2026-12-19)

First public alpha release as `arm-lab`.

### Added

- **Web panel & 60 Hz control agent:** Local agent and zero-build browser panel (Control, Record,
  Datasets, Jobs, Diagnostics, Settings) with light/dark themes, live 3D SO-101 view (follower +
  leader ghost, 2D fallback), joint strips, rest pose, smooth approach/park and persistent `Space`
  emergency stop on every page.
- **Single-flow browser setup (`armlab open`, `armlab setup --web`):** Identify USB serial ports by
  unplugging a cable, probe and preview multiple named cameras (verifying formats with LeRobot),
  and run interactive 3D arm calibration with live range tracking and motor write-back — switching
  between setup and run mode in one process. `armlab connect HOST --setup` runs setup remotely
  (e.g. on a Jetson Orin) from your browser.
- **Crash-safe LeRobot v3 recording:** User-paced episodes with multi-camera tracking, one file per
  episode flushed immediately with `fsync`, append to existing datasets, per-episode quality stats,
  free-disk guard, non-destructive trash/restore, `armlab dataset validate` and `repair`.
- **Opt-in streaming H.264 video encoding (`record.streaming_encode`):** Bounded RAM-to-MP4
  background encoding during recording on both LeRobot 0.4 and 0.7 lines, reducing end-of-episode
  save time while keeping durable per-episode files and safe failure handling.
- **Dataset delivery & background jobs (`armlab send`, `armlab jobs`):** Upload datasets to the
  Hugging Face Hub (private by default, local CLI login only) or copy over SSH/rsync
  (`targets.yaml`, `armlab targets check`) with pre-transfer preview, explicit approval and
  post-copy verification, running in isolated worker processes.
- **Diagnostics & benchmarking:** Live Diagnostics page (host CPU, Linux processor temperature
  `host.temp_c`, WebSocket round-trip time, 60 s history, camera ages/FPS), `armlab doctor --json`
  with writeability checks, and read-only `armlab benchmark` (`--attach`, `--compare`, isolated
  mock default).
- **Cross-platform & two LeRobot lines:** Supports Linux (including Jetson Orin / Raspberry Pi),
  macOS and Windows (`armlab/oscompat.py`), plus both LeRobot 0.4.x (Python 3.10–3.11) and 0.7.x
  (Python 3.12–3.13) via `armlab/hw/lerobot_compat.py` with lazy imports and a built-in mock
  device (`armlab open --demo`, `--mock-fault`).
- **Release automation:** Tag-driven GitHub Release workflow (`.github/workflows/release.yml`),
  version/changelog verifier (`tools/release_notes.py`) and [docs/releasing.md](docs/releasing.md).

### Changed

- **Control-loop & preview performance:** Preview JPEG encoding runs only while a stream is
  watched; periodic health reads are staggered one arm per health tick and deferred past recording
  observe ticks; display-only follower position reads are paced to publish cadence; serial port
  enumeration is cached off the control loop; dataset save threads run at lower priority.
- **Graceful shutdown & recovery:** `armlab stop` shuts down via a token-guarded local API (parking
  the arm on Windows as well as POSIX) and waits up to 5 minutes for an active save; dropped
  cameras reopen in the background without ending teleoperation or the whole recording session.
- **Cross-root dataset safety & CLI consistency:** Dataset operations bind to the selected folder
  and share one lock across recording, deletion, repair, validation and jobs; busy datasets return
  exit code 2 with clear `error:` messages; unused failure hints removed; panel sidebar and title
  show `device @ host`.
- **Apache-2.0 licensing & documentation:** Added `LICENSE`, `NOTICE`, vendored asset licenses,
  OS-specific install guides and README with light/dark panel screenshots.

### Security

- **Loopback-only binding & paired sessions:** The agent binds strictly to `127.0.0.1`, refuses
  cross-origin and DNS-rebinding requests, sets `Cross-Origin-Resource-Policy: same-origin` and a
  strict Content-Security-Policy, and pairs local/SSH browser tabs via one-time links with
  single-operator control (viewers can still trigger E-STOP).
- **Safety & hardware guards:** Emergency stop and safety trips latch and hold before cleanup;
  repeated E-STOP presses no longer lower the arm; failed holds in `STOP` latch `ESTOP` with torque
  on; USB adapter serial checks block swapped cables; bounded 10 ms camera frame-lock waits keep
  E-STOP responsive; NaN joint values and inconsistent safety thresholds are rejected.
- **Transfer & process hardening:** SSH transfers validate/quote dataset names, reject unknown or
  changed host keys, verify archive completeness and re-verify approved deletions; `armlab stop`
  verifies process identity before signaling; HF tokens are never accepted over HTTP and are
  redacted from job logs.

### Fixed

- Fixed Windows background agent startup from virtual environments so the real interpreter PID is
  recorded and verified shutdown succeeds.
- Fixed Windows timer resolution (1 ms during runtime) and shared `time.perf_counter()` across
  worker, preview and cameras.
- Fixed recorded actions to store the actual goal sent to the follower (after
  `max_relative_target`) with observations captured before sending, and rejected incompatible
  `record_hz` / `teleop_hz` ratios.
- Fixed LeRobot 0.4.4 recording compatibility (`encoder_threads` mismatch), discarded/re-recorded
  frame cleanup on 0.4, multi-camera sequential encoding, and sending goals when a camera is
  closed.
- Fixed software joint limits to operate in degrees instead of ±100 so wide-range joints and
  `joint_margin_deg` behave accurately.
- Fixed SIGTERM shutdown handling so the arm parks and releases torque before exit.
- Fixed dataset list, symlink handling, empty-session completion, deleted-episode sync on re-upload,
  and queued job locking edge cases.
