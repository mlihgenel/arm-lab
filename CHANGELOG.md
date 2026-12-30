# Changelog

All notable changes to `arm-lab` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/) (see [docs/releasing.md](docs/releasing.md)).

## Unreleased

## 0.3.0 (2026-12-30)

### Breaking

- **arm-lab needs Python 3.12 or 3.13 and LeRobot 0.7.1 or a newer 0.7.** LeRobot 0.4, Python 3.10 and 3.11 are no longer supported; 0.2.0 is the last version for them. After an update in such an environment `armlab` says what to do. Datasets, models, settings and calibration made with 0.2 stay usable. A Jetson with JetPack 6 can use the new versions, with its GPU: see [docs/install.md](docs/install.md#jetson-orin-with-jetpack-6).
- **arm-lab is installed from a clone:** `git clone`, `cd arm-lab`, `make start`. Everything goes into `.venv` in that folder, and the first start needs no LeRobot and no PyTorch; `make arms` adds them for real arms. `make here` uses an environment that already has LeRobot and changes no version in it, `make update` gets the newest version, and `make link` makes `armlab` work in every folder. On Windows, `start.cmd` does the same. The `curl` command of 0.2 no longer installs: it says how to do it now, and can still remove what it installed. See [docs/install.md](docs/install.md#from-the-old-installer).
- **Built-in simulated scenes have changed.** `cube` and `pencil` now have firmer contact and other weights, and so another `scene_id`. New episodes cannot be added to simulated datasets that were made in the earlier ones: record a new dataset instead.
- **The old panel at `/old` is gone.** The new one does everything it did; bookmarks of the old address and its pages open the matching new pages.

### Added

- **An assistant in the panel.** Tell the arm what to do in plain words, right beside it: **Operate**, **Record** and **Run** have the tabs **Assistant** and **Controls**. It moves only the simulated arm, and only after you allow it. It reads your datasets, trainings and tests, and prepares new episodes, tests, scene changes and trainings as cards: nothing begins before you press the button, and a paid training still shows its price first. `armlab assistant setup` installs it and asks for your own Anthropic key; a monthly limit, $10 at first, is set under **Settings → AI apps**. See [docs/usage.md](docs/usage.md#the-assistant-in-the-panel).
- **The assistant controls the simulated environment.** After you allow it, it can connect the simulated arm, switch scenes, and run downloaded models in their training scenes. See [docs/usage.md](docs/usage.md#let-it-move-the-simulated-arm).
- **Try changes to the simulated table.** Ask the assistant to change the lights or objects live, put them back, or keep the scene after you approve its card. See [docs/usage.md](docs/usage.md#let-it-move-the-simulated-arm).
- **The assistant knows what you look at.** With a dataset, an episode, a training or a scene open, ask "is this ready to train?"; **About: …** over the message shows what goes along, and **×** leaves it out. It also opens a page when you ask. See [docs/usage.md](docs/usage.md#the-assistant-in-the-panel).
- **The assistant goes with you.** **Open in a window** takes the chat out of the panel: move it, change its size and use it on every page. **Make it small** leaves a bubble that says what the assistant does, and has **Stop** on pages without one. See [docs/usage.md](docs/usage.md#the-assistant-in-the-panel).
- **Let the assistant run an experiment.** Say what the simulated arm should learn; after you start its plan it makes episodes, tests models and goes on by itself for days, within limits you see. Each training still waits for your approval of its price, and one last test at 50 new places decides. See it under **Training → Experiments**. See [docs/usage.md](docs/usage.md#let-it-run-an-experiment).
- **The assistant warns before an experiment or a training that may well fail.** With few simulated episodes, its card says so with the results of your earlier models; with a start area that the gripper camera misses, it says from how much of it. It stops nothing. See [docs/usage.md](docs/usage.md#let-it-run-an-experiment).
- **Connect your own AI app.** Claude Code, Claude Desktop or Codex can say how the arm is and what the lab has, and build simulated scenes from a description: it checks a scene, corrects what the arm cannot reach or lift, shows a picture and saves it. Make a key in **Settings → AI apps** and run the command shown there. An app cannot move or connect a real arm, delete, upload, change settings or spend money, and **Activity → AI calls** lists what it asked for. See [docs/usage.md](docs/usage.md#connect-an-ai-app).
- **Your AI app can move the simulated arm.** After you switch it on under **Operate → AI apps**, it can put an object into a container, play an episode or run one of your models: "put the cube in the bin". The way is worked out and tried in the simulation first. Every page shows that it moves, with **Stop**; an E-STOP, closing the tab, closing the app or deleting its key ends it. Never a real arm. See [docs/usage.md](docs/usage.md#let-it-move-the-simulated-arm).
- **Ask your AI app about your data and models.** It reads datasets and the problems of their episodes, whether two can be merged, trainings with their loss, cost and log, and how often each model worked. It can leave a suggestion, such as a training with its reason, on **Home** and under **Training**: you open it, see the price and decide. It starts nothing itself. See [docs/usage.md](docs/usage.md#ask-it-about-your-data-and-models).
- **Let an AI app see recorded pictures.** With separate permission when making a key in **Settings → AI apps**, it can see up to eight frames of an episode. With Look and act it can also leave suggested episode outcomes for you to review. The pictures permission is off by default. See [docs/usage.md](docs/usage.md#connect-an-ai-app).
- **Make episodes in your own scenes.** **Make episodes** at a scene on the **Scenes** page, or `armlab sim generate --scene <name>`, has the simulated arm do the task by itself and records it as a new dataset, now also in scenes you made. Only episodes that work are kept. A connected AI app that may **Look and act** can start it too. See [docs/usage.md](docs/usage.md#make-episodes-without-a-person).
- **Test models automatically in simulation.** **Test in simulation** on the **Run** page or a model's page (and `model_exam` for a connected AI app with **Look and act**) tests one or two downloaded models in the background across shared starting places on a steady virtual clock, without moving the arm on **Operate**. Results are shown with per-model area breakdowns, and how often the object was not in the first picture, under **Run** and linked from **Activity**. See [docs/usage.md](docs/usage.md#test-models-automatically-in-simulation).
- **The last test in simulation is marked on the table** of the 3D view on **Operate**: where the object lay when the model worked, and when it missed. The marks can be cleared, and no camera sees them.
- **More freedom in simulated scenes.** Things can be made of parts, such as a hammer or a key, and there are cones, ramps and triangles. A thing can stay in its place as an obstacle, the table can have any colour, and the light can be set: up to four lamps that are switched on and off and dragged in the view, each with its strength, colour and shadow. All of it works in the scene editor, in the scene file and for a connected AI app. See [docs/configuration.md](docs/configuration.md#scenes-of-your-own).
- **The check of a scene looks through the gripper camera too.** Episodes that the simulated arm makes have no other picture, so where that camera does not see the object at the start, a model learns nothing. **Check** now says how much of the start area is missed as the gripper is turned, and from where the object is nearly always seen. See [docs/configuration.md](docs/configuration.md#scenes-of-your-own).

### Changed

- **A calmer logo.** The panel shows the gripper alone, and the README and the list of devices show it beside the name.
- LeRobot is installed with PyTorch 2.10 or newer: with an older one it does not start.
- When something is missing, the message names the command for the way arm-lab was installed.
- The oldest package versions that arm-lab accepts are now ones it is tested with: FastAPI 0.128, pydantic 2.11, PyYAML 6.0.1 and OpenCV 4.10. An installation with older ones gets newer ones with the next update.
- `armlab connect` finds arm-lab in `~/arm-lab` on the other computer without an activation command.
- On a computer without a browser, such as a Raspberry Pi over SSH, `make start` and `armlab open` no longer end with an error once the agent runs. They say how to open the panel.

### Fixed

- A model no longer misses because the simulated gripper is turned otherwise than in its training: the assistant and **Test in simulation** turn it as the model learned, and **Run** says when it differs and turns it with one button.
- Simulated objects no longer sink into or pass under the table when pressed, flex in the gripper, or keep rolling from a light touch.
- When an AI app moved the simulated arm, the camera on the gripper could rub against the shoulder on the way. Such ways are no longer taken.
- On a Linux computer without a screen, such as a Raspberry Pi or a Jetson over SSH, the cameras of the simulation ended the simulated arm. They are drawn without a window there now, through EGL. Where that is missing too, the panel says what to install.
- A scene with many things made of parts could end the simulation: there was too little memory for all that touches.
- arm-lab no longer accepts an OpenCV (4.10.0.82) that does not work with NumPy 2.
- `armlab doctor --sim` and `armlab sim generate` work on a computer without arms too, as `armlab start --sim` does. They asked for a device file.
- A setup page that was loaded again could go on saying "No port yet" until it was loaded once more.
- Right after the setup of the arms, **Home** could say for up to 30 seconds that the models could not be read, or that nothing is recorded. **Home** and **Datasets** now ask once the change of the device is over.

## 0.2.0 (2026-12-26)

### Added

- **One command installs everything** on macOS and Linux (`install.sh`): Python, LeRobot and versions that work together, in an environment of its own, without `sudo`. The same line updates arm-lab.
- **A new panel.** It opens wherever the old one did (`armlab open`, `panel`, `connect`, `setup --web`). The old panel is still at `/old` in this version and will be removed in the next one; bookmarks of its pages open the matching new ones.
  - **Home** says what the next step is, beside a large 3D arm that you can turn and let wave, bow or dance while no arm is connected; only the drawing moves. **Operate** drives the real and the simulated arm in one place, with a large 3D view or camera, and changes between them in one step: the real arm goes to its rest pose and lets go first, and never connects by itself.
  - **Record** has a countdown and clock large enough to read from the arm, **Rehearse** to try the length of an episode without recording, and shows each episode before it is saved if you want.
  - **Run** has **evaluation rounds**: one to four models get the same tries in a mixed order, and the report says how often each worked, why tries failed, and whether the difference can be chance. In the simulation **Run all** does the tries by itself.
  - The **episode viewer** in Datasets plays every camera, the arm in 3D and a chart for each joint (command and measured) on one timeline.
  - **Training** compares two to four trainings in one chart. **Diagnostics** says what is wrong and where to go on, and makes a report for a helper.
- Move the simulated arm without a leader arm: each joint has a slider on the Operate page. Stop and the emergency stop hold it at once, and a real arm is never moved this way. This also works on a computer whose arms are set up but not plugged in: the simulated arm connects without the leader, and **Connect the leader** adds it later.
- An arm that is not plugged in is named when you connect ("The leader arm was not found"), once and in plain words.
- Drive a simulated SO-101 follower with your leader arm on the Operate page (or with `armlab start --sim`), with the optional `arm-lab[sim]` packages. A table with a cube and a bin is shown from behind, from the side or from above, and **Reset scene** puts the cube in a new place without disconnecting. **Scene** (or `--scene pencil`) puts a pencil and a holder on the table instead.
- Record in simulation from the Record page: the cube gets a new place before every episode, the dataset has the structure of a real SO-101's and is marked **Sim**, and simulated and real episodes are never mixed in one dataset. The page shows whether the object is in its place, and **Keep only successful episodes** leaves out the episodes that end without it.
- A device with two cameras also has two in the simulation: the one on the gripper and one that sees the whole table. Both are shown, recorded and generated.
- Simulate your own scene: a YAML file in the data folder (`scenes/<name>.yaml`) says what is on the table, where it begins and what the task is. It is chosen like the built-in scenes or with `--scene <name>`; a mistake in the file is named with its field. A scene has at most 20 objects and 20 containers. It has a light (`studio`, `workshop`, `dusk`) with shadows and a table of oak, white, felt or steel; the built-in scenes look as before. Merging datasets whose scenes look different gives a warning. The Scenes page lists, copies and checks scenes, and has an editor in which they are put together with the mouse or the keyboard, and a connected simulated arm can change its scene; nothing is recorded in a scene whose check says that the task cannot be done. Every dataset keeps the scene it was recorded in. See [docs/configuration.md](docs/configuration.md#scenes-of-your-own).
- Make simulated episodes without a person with `armlab sim generate`: a program does the task with places, look and physics that differ from episode to episode, and only episodes that pass every check are kept. Activity shows the progress.
- Replay a recorded episode on the simulated arm from the dataset's page: the arm gets the recorded goals again, with the cube where it was in a simulated episode. The real arm is never moved by a replay.
- Run the installation checks in Diagnostics, under Computer.
- Edit preview, recording rate, dataset folders, trash and the per-training spending limit in Settings (with automatic backups and confirmation for raising the limit or emptying the trash); see SSH computers and safety thresholds.
- Preview and import LeRobot v3.0 datasets from a folder or Hugging Face in the panel or with `armlab dataset import`.
- See the agent's Hugging Face account in Settings and review the account and visibility before uploading.
- Sign in to Hugging Face in Settings with a short code that you approve on huggingface.co, and sign out. The token never passes through the panel. With older clients the panel shows the command to run instead.
- A training that might outlast the Hugging Face login is refused before it costs anything.
- See in Datasets whether this copy is the uploaded one, and check the Hub on request.
- Compute a SHA-256 digest of the transfer payload with `armlab dataset revision`.
- See whether datasets can be merged, and every reason why not, with `armlab dataset compare`. It changes nothing.
- Merge datasets into a new one on the Datasets page or with `armlab dataset merge`: the panel shows whether they fit together before it starts. The originals stay as they are, every episode keeps where it came from, and a model trained on real and simulated episodes starts where the real arm did.
- Record the exact Hub data commit and check the uploaded files at that revision.
- See and copy an upload's data commit in Datasets and Activity.
- Verify SSH copies by content and flag same-size changes in transfer previews.
- Train ACT on Hugging Face Jobs from an uploaded dataset, in the panel or with `armlab train`: the most it can cost is shown and approved first, and the model is checked on the Hub.
- Follow a training on its own page: a progress bar, its loss and L1 charts, the learning rate, how long it has run, about what it has cost, an estimate of the time left, and warnings when it will not finish within its time limit or its loss is no longer a number. `armlab train status` prints the same without the chart.
- See the models of your trainings on the Training page, also those started on another computer. Continue a training from its newest checkpoint, or train a model on other data; the result is a new model. In a terminal: `armlab train models` and `--from`.
- Run a trained model on the arm from the Run page: it is downloaded once, the arm goes to where the recordings began, and Stop, the emergency stop and the health checks work as in teleop. Whether each try worked is kept with the model.
- See advisory motion warnings for still joints, an arm that did not follow, and duplicate episodes in recording and dataset checks.
- Warn in `armlab doctor` and setup when one arm's calibration file covers noticeably less of a joint than the other arm's file.

### Changed

- A new logo: the A of LAB is the gripper of the SO-101, holding a cube.
- `armlab open` and `armlab start` say when a start takes long, and wait up to two minutes for it: the first start in a new LeRobot environment is slow. `install.sh` does this slow part itself, and `armlab open` waits for an agent that is still too busy to answer.
- `armlab stop` no longer waits minutes for an agent that has ended while the `armlab open` that started it is still in its terminal.
- The simulated arm follows its goals as late as a real SO-101 (about 0.1 s). This makes it a new version of the scene: recordings made in the earlier one cannot be continued.
- The panel takes control by itself when it opens and no other tab has it. **Take control** is only needed when another tab had it.
- Start recording while teleop runs: the arm holds still while the dataset opens, then follows the leader again. When **Start recording** cannot be pressed, the page says why.
- The Jobs page is now Training (your trainings, their models and one form for a new training) and Activity (uploads, copies and other background work, with progress bars). Old addresses lead to the new pages.
- The menu shows how many background tasks are waiting or running, and a notice tells when one ends while another page is open.
- One large button is always the next step (Connect, then Start teleop), with Stop beside it. A double click on Connect cannot start teleop.
- Datasets has a search and filters, and one state per dataset. Episodes to delete are chosen by clicking their numbers.
- Episodes with a timing problem are marked, with what was measured.
- Record shows what is missing, where possible with the button that solves it, and says at the end how many episodes the dataset has.
- Each step of the setup says what is missing, and an emergency stop is on every step.
- Calibration compares both arms with their files by itself, shows the joint you are moving in orange, and will not finish before every joint has moved.
- `armlab open` goes straight to Home. Without a device it starts on the simulated arm; the setup is a choice on Home, on Operate and in Settings, can be left at any time, and can leave the calibration for later.
- Settings has a section **Arms**: it calibrates one arm alone, without going through ports and cameras again.
- After the setup Home says what is next.
- The device list marks the device used last. When a device cannot be opened, the list stays and offers to try again.

### Fixed

- `armlab open` no longer uses an agent of another copy of arm-lab, which showed that copy's panel. It is replaced when no arm is connected; otherwise a message says what to do.
- A second camera that stops is reopened by itself, like the first one; before, it came back only after disconnecting the arms. While a recording is open it waits for your **Reopen**.
- The emergency stop and Stop work while the agent closes: the arm goes to its rest pose then, but the panel was already cut off. The arm is now also held before a recording is closed, instead of after it.
- A camera that hangs no longer holds up Disconnect.
- An emergency stop that the agent made by itself, because its control loop was held up, says so.
- The agent's warnings, such as a warm motor or a dataset with problems, are shown on every page.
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
