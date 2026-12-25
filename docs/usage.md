# Usage

Start the agent to open a paired panel. The default port is 8000.

```bash
armlab serve                   # your default device
armlab serve --device mock     # no hardware
```

`serve` opens a paired browser tab when a display is available. After `armlab start`, or when
using `serve --no-open`, run `armlab panel` to open a tab. Pass `--port` when serving on a
non-default port. From another computer, use `armlab connect` ([remote guide](remote.md)).

One tab at a time runs the robot and changes datasets. A page that opens takes control by itself
when no other tab has it; otherwise it is **View only** until you select **Take control**.
Use **You have control → Release control** in the top bar before handing over to another tab. If
the live connection drops, the same tab can recover control after reconnecting unless another
operator has taken it. Any paired tab can send **E-STOP**, even
while its live status connection is reconnecting. A disconnected network can still prevent
delivery, so check the confirmation.

## Simulation selection

Install the optional simulation packages from a local clone with `pip install -e ".[sim]"`, or see
[Install](install.md) for installing from GitHub.
Open **Simulation** in the panel and press **Switch to simulation** while disconnected, or start
with `armlab start --sim`, `armlab serve --sim` or `armlab open --local --sim`. The follower is then
virtual and the configured leader stays. Switching never connects an arm. While the simulation is on,
**Control** only offers the way to it and back; **Switch to the real arm** ends it. A new
`armlab start` uses the real arm again. For a mock leader, use `--device sim` with `serve` or `start`,
or `armlab open --local sim`; that device has no real arm to switch to, and its leader stays still.
Models trained with recordings of the real arm can be tried in the simulation too. The panel displays
**Simulation** on every page.
An agent in the other mode must be stopped before opening the requested mode. Restarting a
running simulation retains that mode. Hardware setup and device settings changes
are unavailable in simulation. `armlab doctor --sim` checks the simulation profile.
The `--sim` flag is for local agents.
The simulated arm follows its goals about 0.1 s late, as a real SO-101 does; Stop and the emergency
stop are not late.
If the simulated gripper is turned compared with your leader's handle, press **Turn gripper 90°** on
the Simulation page until they match. Where a wrist reads zero depends on how the arm was held during
calibration; the choice is kept, and joint values do not change.
Under **Scene** choose what is on the table: **Cube** (a cube and a bin) or **Pencil** (a pencil and a
holder). This is possible only while the arm is disconnected, and the choice is kept. In a terminal:
`armlab start --sim --scene pencil`. Where this guide says cube and bin, the pencil scene has the
pencil and its holder.
**Reset scene** puts the cube in a new place for another try, also during teleop; the arm stays
connected and does not move.

The **Record** page works in simulation as with a real arm, and needs LeRobot
(`pip install 'arm-lab[lerobot]'`). Before every episode, a re-recorded one included, the cube gets a
new place by itself; you see it before you press Next, and **Reset scene** gives it another one. If no
place is free the episode does not start: move the arm away and press Next again. Only the wrist
camera is recorded, whichever view is on screen. The dataset has the same structure as one from a real
SO-101 and is marked **Sim** in Datasets. Simulated and real episodes cannot be put in one dataset, and
a simulated one is only continued in the same scene (the dataset keeps its name) and with the same
gripper turn. An episode during which the
simulation ran at less than 95% of real time is marked with a timing problem.

While an episode is recorded, the page says **Cube in the bin** once the cube has lain there, let go
and still, for half a second. What it says when the episode ends is the episode's result; a cube that
falls in later does not count. The dataset's page tells how many episodes succeeded. With **Keep only
successful episodes** an episode that ends without the cube in the bin is not saved: you record it
again, with the cube in a new place, until the number of episodes you asked for is reached.

#### Make episodes without a person

A program can do the task instead of you, faster than in real time, and make a new dataset:

```bash
armlab sim generate --name <new name> --episodes 60 --seed 1                 # pencil and holder
armlab sim generate --name <new name> --episodes 60 --seed 1 --scene cube
```

It needs LeRobot and the simulation packages. Disconnect the arm first. The work is a background job:
the terminal and the **Activity** page show how many episodes there are, how many tries were kept, why
the others were not and, after three episodes, about how long it still takes. An episode takes about
6 s and 1 MB on a MacBook Air M1.

- Each episode has another place and speed. `--variation all` (the default) also changes the camera's
  position a little, light, colours, friction and weight; `look` leaves out friction and weight, and
  `place` changes only place and speed. The same options and seed make the same movements.
- An episode is kept only if the object ends in its container, the movement and the physics are
  plausible, and the object is in the first picture. After three tries per wanted episode the job
  stops as failed, and the dataset keeps what there is.
- The gripper is turned as saved on the Simulation page; `--gripper-turn` changes it for this dataset.
  The camera, its size and the dataset folder are the device's (`--device`).
- **Cancel**, Ctrl-C or a full disk keep the saved episodes as a valid dataset. If the computer stops
  in the middle, run `armlab dataset repair <name>`.
- While an arm is connected in the panel, real or simulated, the job waits. It goes on when the arm is
  disconnected.
- Nothing can be added to a generated dataset, and an existing one is never written over. To train on
  it together with others, merge them.

The camera card defaults to **Table**, the unrecorded scene overview with a depth cue under the
gripper tip and a small wrist-camera inset in the top right corner. When **Table** is selected,
**Behind**, **Side**, and **Top** switch the table camera angle (persisted across reconnects).
Choose **Recorded view** for the wrist camera alone. The snapshot follows the chosen view;
camera health and recording observations remain tied to the recording camera. Only the operator
can change the view or angle.
If the simulation stops, unlock if needed, then press **Connect** to start a new process.

## Panel tour

Button labels below use the English interface. If a label differs slightly in your version, the
position and function are the same.

A sidebar chooses the page; the bar at the top, with the emergency stop, is on every page.

| Page | What is there |
|---|---|
| Control | Camera, arm view, arm controls, joints, a health summary |
| Simulation | Drive a simulated arm on a table with a cube and a bin, or a pencil and a holder: a large picture, camera angles, arm controls, joints |
| Record | What is still missing before you can record, and the recording form; or the running session. Camera and arm |
| Datasets | The dataset list with search and filter; click a name for its page: overview, upload and copy, edit |
| Training | Your trainings on Hugging Face and the models they left; click one for its progress, charts and details. In the new panel two to four can be compared |
| Run | A finished model drives the arm: download, load, go to the start, start; and how often it worked |
| Activity | Uploads, copies, added datasets and episode edits: progress, output and cancel |
| Diagnostics | Arms, Cameras, Control loop, Computer, Connection and Log. In the new panel one line at the top says what is wrong and where to go on, and **Copy report** makes a text for a helper; names, folders, addresses, serial numbers and tokens are taken out as far as they can be recognized, so read it before you send it |
| Settings | Colour theme, sound, device preview/recording/storage settings, trash, Hugging Face account, training limit, and read-only SSH targets and safety thresholds. In the new panel each section is saved by itself, says before you save whether the arm must be disconnected, and **General** also chooses the page the panel opens on |
| Set up a device | New panel only: finds the USB port of each arm, the cameras and the calibration, and saves the device. It opens by itself on a computer without a device; later choose **Settings → Device → Run setup again** with the arms disconnected. While an arm is being calibrated it is limp: hold it. No arm moves by itself |

The address keeps the page (for example `#/record`), so reloading stays there. Changing pages
never sends a command to the robot, and a running recording continues. The camera preview streams
only on the Control, Simulation, Record and Run pages.

### Diagnostics

Follow an issue in the summary to see its measurements. **Not measured right now** means
the panel has no fresh status. The last 60 seconds of graphs stay available as you switch
tabs. Bookmark a tab directly, for example `#/diagnostics/cameras`.

- **Arms** shows both ports, supply voltage, servo temperatures and calibration differences.
  Writing calibration to the motors still requires confirmation.
- **Cameras** shows frame age and recording readiness for each camera. A preview that is
  not streaming has no current preview rate.
- **Control loop** shows timing, jitter and the last emergency stop latency.
- **Computer** shows processor and disk measurements. Open **Installation checks** here
  to see the cached result. Select **Run checks** to request a new check.
- **Connection** shows message age, round-trip time and the number of open panels.
- **Log** keeps the latest 50 entries. Choose **Errors** to hide other entries.

### Command bar

- **REC**: while a recording session runs, the episode and phase; click it to go to Record.
- **State lamp**: `DISCONNECTED`, `CONNECTING`, `IDLE`, `TELEOP`, `RECORDING`, `RESETTING`,
  `SAVING`, `REPLAY`, `PARKING`, `POLICY`, `ERROR`, `ESTOP`.
- **Hz**: the real rate of the control loop.
- **Torque**: whether the follower's motors hold position.
- **Connection**: whether the browser still receives status from the agent. If it drops, the
  panel says so and reconnects.
- **EMERGENCY STOP**: stops motion at once and locks all motion commands. Press the **Space**
  key anywhere on the page (except in a text field) for the same effect. The bar shows whether the
  agent confirmed it; an unconfirmed stop is sent again up to three times, and "NOT confirmed"
  means: press again and check the connection. Use the unlock button to release it; the arm is
  never moved automatically afterwards. By default the arm holds its
  position with torque on (`estop_mode: hold`, [configuration.md](configuration.md#safetyyaml)).

### Arm controls

The large button is the next step: **Connect**, then **Start teleop**. While something runs it only
names it, and during a recording it is a link to it. **Stop** has its own place beside it and
never moves. Right after the large button changes it takes no click for 0.8 seconds, so a double
click on **Connect** cannot start teleop. **Save rest pose** and **Disconnect** are in the **⋯** menu.

### Camera

Shows the first configured camera. **Snapshot** opens a single frame in a new
tab. On the Control page the **Preview** menu has the preview rate (off, 2, 10, 15, 30 fps) and the
width (320 or 640 px).

- The rate is an upper limit. A slower camera sets the pace.
- Lower rates and 320 px cost less CPU and bandwidth. 30 fps needs roughly three times the
  bandwidth of 10 fps. Pick 10 or 2 fps on a slow link or when the device CPU is high.
- The choice does not affect recorded datasets. It returns to the device file's `preview.fps` and
  `preview.width` when the agent restarts.
- The menu also shows the measured preview rate, the age of the newest camera frame and the
  age of the preview frame. A CPU readout shows the load on the device: *agent* is the arm-lab
  process (100 means one full core, like `top`); *device* is the share of all cores (Linux only).
- During recording the preview follows `preview.during_recording` (`off`, `low`, `normal`).
- If the preview stalls, the panel removes the stale picture. Recording can continue if the
  camera still captures.

### Arm pose and joints

A 3D model of the SO-101 moves with the arms: the follower solid, the leader as a see-through
ghost on top of it, so a tracking difference is visible at a glance. Drag to turn the view, scroll
to zoom, or pick **3D**, **Side**, **Front** or **Top**. It is drawn in your browser from the
status messages, so it costs the robot computer nothing. Without WebGL a 2D side view is shown
instead.

One strip per joint shows the follower and the leader (body joints in degrees from the middle of
the calibrated range, gripper 0 to 100); a green mark shows the saved rest pose. The model and the drawing are for viewing only and are
never used for control.

### Robot controls

| Button | What it does |
|---|---|
| Connect | Opens the buses and checks ports, voltage and calibration. Motors do not move. `DISCONNECTED` to `IDLE`. LeRobot loads on the first connect |
| Start teleop | The follower first moves smoothly to the leader's pose, then follows it |
| Stop | Ends teleoperation (the arm holds position). During recording it stops the recording and discards the running episode |
| Save rest pose | Stores the follower's current pose as the rest pose (after a confirmation) |
| Go to rest pose | Moves smoothly to the saved rest pose. Needs a saved pose |
| Park | Goes to the rest pose, turns torque off and disconnects |
| Disconnect | Asks whether to go to the rest pose first. Without parking the arm goes limp where it is. Parking is offered only from `IDLE`; after an emergency stop or an error, disconnect directly |

The rest pose is saved per device. If the calibration changes afterwards, the panel marks the
pose as stale; save it again.

### Recording

Fill in the form while connected and idle:

| Field | Meaning |
|---|---|
| Dataset name | Lowercase letters, digits, `_` and `-`, at most 64 characters, starts with a letter or digit. An existing name is refused, but you can add episodes to that dataset |
| Task | Free text, 1 to 200 characters, stored with the dataset |
| Episodes | 1 to 500 |
| Episode length | 1 to 600 seconds |
| Countdown | 0 to 10 seconds before each episode; 0 turns it off |

The list above the form shows what a recording needs. A line that is not met has the button that
solves it, for example **Connect** or **Reconnect camera**; when nothing is missing the list folds to
**Ready to record**. For a finished dataset that was
recorded here, **Add to it** appears under its name; an imported one does not take new episodes.

Press **Start recording** on the Record page, also while teleop runs: the arm then holds still until
the dataset is open. The follower moves to the leader's pose, then you pace the episodes:

1. **Ready**: wait. Press the primary button (**Start episode N**) when you want to begin.
2. **Countdown**: optional. The same button skips it.
3. **Recording**: the operator moves the leader. The button ends the episode early.
4. **Saving**: the episode is encoded. The follower keeps following the leader. The button queues
   the next episode so it starts as soon as saving ends.
5. After the last episode the dataset is closed (**Finalizing**).

Keyboard shortcuts while a recording is active, on the Control, Record and Diagnostics pages (not
while typing in a field). Space works on every page:

| Key | Action |
|---|---|
| Enter or Right arrow | Start the episode / skip the countdown / end the episode / queue the next one |
| Left arrow | Re-record the current episode (asks for confirmation; the episode is deleted) |
| Esc | Finish the recording (asks for confirmation). Esc also closes an open confirmation box |
| Space | Emergency stop (anywhere outside a text field) |

**Finish recording** saves the running episode if it is at least 1 second long, and closes the
dataset. The **Stop** button during recording discards the running episode instead. The sound
toggle turns the countdown and recording beeps on or off.

When the recording ends, the page shows how many episodes the dataset now has, and leads to it, to
more episodes or to a new recording.

If the camera stops during an episode, that episode is discarded and the session stays open in
**Ready**; episodes already saved are kept. Record the episode again once the picture is back. A
new episode does not start while the camera sends no frames.

The agent reopens a camera that went silent by itself, without touching the arms: teleoperation
goes on meanwhile. If it cannot, it tries again after 2, 5, 10 and then every 30 seconds, and the
**Reconnect camera** button tries at once. Further cameras come back in the same way, but while a
recording is open only when you ask for it: **Reopen** in the new panel, or disconnect and connect. The Diagnostics page counts the drops; a camera that drops
repeatedly usually has a bad cable.

### Arms, calibration and log (Diagnostics)

- **Arms (health)**: voltage and temperature per arm with the warning and stop levels from
  `safety.yaml`, the hottest servo, and a count of suspicious readings (see
  [configuration.md](configuration.md#safetyyaml)).
- **Arms (calibration)**: for each arm, the file and motor values that differ. If they differ the arm is
  not configured and not moved. A button writes the file's calibration to the motors, after a
  confirmation. Writing to the follower turns its torque off first, so support the arm or bring
  it to rest before you press it; the agent reconnects afterwards. A hint explains common failures: swapped ports (`port_swap`), calibration
  mismatch, low voltage, overtemperature, lost link.
- **Log**: recent events of the agent. The full log is in `~/.local/state/armlab/logs`
  (Windows: `%LOCALAPPDATA%\armlab\logs`); `armlab logs` shows it.
- The bottom of the sidebar shows the short version; full software versions are in **Settings → General**.

### Datasets

Lists datasets under `datasets.write_root` (writable) and `datasets.read_roots` (read-only), with
name, task, episodes, length, cameras, date and state. Search looks in the name and the task; the
filter shows the datasets that are ready to train, not uploaded, or need attention. Each dataset has
one label, for what matters most:

- **Open session**: a recording session is open.
- **Linked folder**: a link to a folder outside the configured ones. Select the original dataset.
- **Not completed**: the session ended without closing the dataset, or the episode counters do
  not match. Run `armlab dataset repair <name>` before you train on it.
- **Check failed**: the dataset is not consistent (its page shows the first findings; run
  `armlab dataset validate <name>` for all).
- **Timing problems**: camera frames came late or were used twice in some episodes.
- **Local changes**, **Uploaded**, **Verification needed**, **Not uploaded**: how this copy compares
  with the one on Hugging Face ([Check a dataset revision](#check-a-dataset-revision)).

Click a dataset for its page. The button at the top is the next step: **Upload**, or **Train** once it
is uploaded. When it cannot be used, the reason is written below. **Overview** shows its size, what is
known of its quality (also whether it was repaired), its state on Hugging Face, and its folder.

Every dataset is checked when its session closes: episode and frame counts, joint values that are
not numbers, and the number of frames in every video. A video with more frames than its episodes
is how datasets recorded before the re-record fix show that problem.

### Watch the episodes

The new panel (`/next`) plays the recorded episodes of a dataset: the video of every camera, the arm
in 3D, and one chart for each joint with the command (`action`) and the measured position
(`observation.state`). All of them show the same frame; drag in a chart or on the time line to go
to another. `K` plays and pauses, `←` and `→` go one frame, with Shift one second, `↑` and `↓` to
another episode. Space stays the emergency stop. The list marks episodes with a timing problem, a
missing file, or an arm or gripper that never moved.

Nothing in the dataset is changed. LeRobot keeps several episodes in one video file, so the agent
first cuts the chosen one into a small clip (at most 640 px wide), which takes a few seconds the
first time; the arm and the charts play meanwhile. Clips are kept in the state folder, at most
500 MB. While a recording runs no new clip is made, and the dataset being recorded opens only
afterwards. This needs LeRobot's dataset packages on the agent's computer.

### Continue a dataset, delete one

Select a dataset on the Datasets page. If multiple rows have the same name, the list shows their
folders; check them before sending or editing. Each row has its own link. If the folder
disappears or is replaced, refresh and select the intended dataset again. For a linked folder,
add the original parent directory to `datasets.read_roots` and select the original row.

- **Continue recording** adds episodes to it (a closed or repaired dataset of this computer's
  writable folder). The agent refuses when the frame rate, the robot, the cameras or the
  calibration differ from the dataset's, so one dataset never mixes setups. The task may differ.
  It also refuses a dataset without episodes, or one whose episode count disagrees with
  arm-lab's own record of it (run `armlab dataset repair <name>` first). A recording session that
  saved no episode does not leave an empty dataset behind.
- **Edit → Move to trash** moves it to `<datasets folder>/.trash/`. Nothing is removed from the disk until you
  empty the trash:

```bash
armlab dataset delete <name>
armlab dataset restore              # what is in the trash
armlab dataset restore <entry>
armlab dataset empty-trash          # deletes for good; asks first
```

### Add an existing dataset

Use **Datasets → Add dataset** on the agent computer. When connected through a tunnel,
the folder picker shows the agent's files. Copy the folder there first or choose Hugging Face.
The same review is available from the command line.

```bash
armlab dataset import ~/Downloads/pick_cube --name pick_cube
armlab dataset import --hub user/pick_cube --revision main
```

Use an unpacked LeRobot v3.0 dataset. Check the name, file count, skipped items, free
space and training warnings before confirming. Use `--yes` to skip the prompt. The Hub
source also accepts a dataset URL and downloads the reviewed commit. For restricted
repositories, sign in on the agent computer and accept any required terms on Hugging Face.

The original stays untouched. The local copy appears after validation. You can delete
episodes, but cannot continue recording into it. A verified Hub copy is ready for training
if its features are compatible. For a folder or a repository with extra dataset files,
upload your copy first. Share it only with permission. Imported datasets keep the known
license. An unknown license is omitted unless you specify `armlab send ... --license`.

### Compare datasets

LeRobot trains on one dataset at a time, so recordings that should be trained together have to be
merged first. This command says whether they can be, and lists every reason why not:

```bash
armlab dataset compare <name> <name>          # two or more, by name or path
armlab dataset compare <name> <name> --json
```

It only reads: nothing is converted, merged or stored. The frame rate, robot type, format version,
joints (names, order, type), cameras (name, size, video or images) and all other features must be
equal. So must the videos' codec, pixel format and frame rate; only the encoder's settings, such as
quality and preset, may differ. Every dataset must be complete and pass its check, datasets of a real
arm must have the same follower calibration, and no episode may be in two of them.

Warnings do not prevent merging: one dataset with at least five times the episodes of another,
different task texts, motion or timing problems, repeated episodes, an unknown calibration, and
different sources, or a source that only some of them record. A dataset that does not say whether it
was recorded on a real or a simulated arm is shown as `not recorded`.

The exit code is 0 when they can be merged, 1 when they cannot, and 2 when they could not be
compared, for example when one is missing, unreadable or being recorded.

### Merge datasets

```bash
armlab dataset merge <name> <name> --output <new name> --dry-run   # only show what would be made
armlab dataset merge <name> <name> --output <new name>
```

This makes a new dataset in the writable folder. It starts only when `compare` finds no reason
against it; the originals are read, never changed, and compared with their earlier state at the end.
Merging needs LeRobot 0.7: on a computer with LeRobot 0.4, copy the datasets to the one you train
from. A merged dataset cannot be continued: record a new one and merge that.

arm-lab's record of the new dataset (`meta/armlab.json`) names the originals and, for every episode,
which original and which source (real, simulated or mock) it is from. This stays right when episodes
are deleted, and goes along when the dataset is uploaded or copied, without the originals' names.

Real and simulated datasets can be merged. The summary then counts frames, because training picks
frames: "15 real + 60 simulated episodes, 80% of the frames are simulated." A model of such a dataset
starts where the real episodes began and is checked against the real arm's calibration, so that
calibration must be known. If only some of the datasets say where they were recorded, say it for the
others with `--source <name>=real` (or `sim`, `mock`); it is never guessed.

In the panel, choose **Merge datasets** on the Datasets page and select two or more datasets. The
panel says whether they fit together and why not, and asks where a dataset was recorded when that is
not written down. Name the new dataset and press **Merge**: the work continues in Activity, where it
can be cancelled. Nothing is checked or merged while a recording is open or a model drives the arm. A
merged dataset with real and simulated episodes has the label **Sim + real**; its page names the
datasets it was made of and counts the episodes of each source.

### Check a dataset revision

```bash
armlab dataset revision <name>
armlab dataset revision <name> --rehash --json
```

Use a name in the device's dataset folder or a path to a closed dataset. The command
records a SHA-256 digest of the files that arm-lab sends. Local transfer history and
absolute paths are excluded. File hashes are cached by path, size and modification
time. Use `--rehash` if a file may have changed without a size or timestamp change.

The status compares local content with the last verified upload, without contacting the Hub.
`uploaded` means the digests match, `local_changes` means they differ, and `unverified`
means there is no verified upload to compare with. For read-only datasets and datasets
without an arm-lab sidecar, revisions and transfer history stay on this computer under
the state directory's `revisions/` folder.

The **Datasets** page uses cached file hashes and local metadata. **Uploaded revision**
means the local files match the recorded upload. **Local changes** can also mean a
file's size or modification time changed. **Verification needed** appears when the
cache or upload record is missing. Run the revision command above to refresh the cache.

Opening the list makes no Hub requests. The operator can choose **Check on Hub**
to compare the repository's current branch head and visibility with the recorded upload.
The dataset's page shows the time of the last check. **Could not check** means the remote state
is unknown, even if the local files still match.

### Upload to Hugging Face

Sign in once on the computer that holds the datasets (the robot computer). In the panel, open
**Settings → Hugging Face** and check the computer name, which matters when you use a tunnel. Then:

1. Choose **Sign in**. The panel copies a short code and opens Hugging Face in a new tab. If your
   browser does not allow that, copy the code and choose **Open Hugging Face**.
2. Sign in to your account there, paste the code and approve. The code is good for a few minutes.
3. Close that tab. The panel shows your account by itself.

Hugging Face sends the token straight to that computer, where the Hugging Face client saves it for
every program. arm-lab never asks for the token and the panel never sees it. Only the tab in
control can sign in, and only that tab sees the code. An earlier login stays saved beside the new
one. `hf auth switch` goes back to it.

This login renews itself about a day before its 30 days are over. A training sends its model with
the login of its start, so arm-lab refuses one that might still run at the renewal: sign in again
first, or choose a shorter time limit.

The panel shows a command instead of the button with older clients, such as the one LeRobot 0.4
uses: run `hf auth login` in the LeRobot environment of that computer (older versions:
`huggingface-cli login`) and choose **Refresh**. A fine-grained token with write access to your own
repositories is enough. A login from the `HF_TOKEN` variable is used before a saved one and can only
be changed where the variable is set.

**Sign out** removes the login in use from that computer, for every program, and the Hugging Face
password saved in git. Other saved logins and trainings that already run are not touched. Signing in
or out waits for uploads, downloads and training starts of the panel, but does not see an
`armlab send --hub` that runs in a terminal.

On the dataset's page, **Upload & copy** starts a job with the repository
`<your user>/<name>`, private unless you say otherwise. A public dataset shows your camera video
to everyone. Review the account, destination and visibility before approving.
If the account or destination changes, review the updated preview and approve again.
To upload from a terminal in the foreground, run

```bash
armlab send <name> --hub                      # private repository <your user>/<name>
armlab send <name> --hub --repo-id org/name
```

Datasets from older versions or other tools, also in read-only folders, can be sent too; an
unfinished recording cannot. Only a dataset that passes its check is uploaded: `meta/` (including `armlab.json` with
the task, versions and calibration hashes), `data/` and `videos/`. An existing
public repository is never used for a private upload.

The terminal prints the data commit ID after arm-lab checks file names and sizes at
that commit, plus SHA-256 hashes where Git LFS provides them. Datasets and Activity show the
same ID in short; **Copy** takes the full one. Keep this ID to identify
the uploaded data. Updating the dataset card can advance the branch separately.
Previewing another upload to the same repository checks the expected branch head and
visibility again. A failed upload or verification leaves the previous upload record intact.

### Train on Hugging Face Jobs

An uploaded dataset can be trained on a rented Hugging Face GPU. This is paid: the account needs
credit ([billing](https://huggingface.co/settings/billing)), and the login needs the right to
write repositories and run Jobs. The policy is ACT, with LeRobot 0.7.1 and no package newer than a
fixed date.

On the Training page choose **New training** and a dataset, or open the dataset on the Datasets
page and choose **Train**. Set the GPU, the steps and the time limit, then **Review training**.
The review shows the account, the exact data commit, the new model repository and the most it can cost: the whole time limit at the current price. Storage
on Hugging Face is not included. Nothing is started before **Approve and start**. If the price,
the account or the data changed meanwhile, review again. From a terminal:

```bash
armlab train hardware           # GPUs and prices now
armlab train plan <name>        # what it would use and cost; starts nothing
armlab train start <name> --steps 50000 --gpu t4-small --minutes 300   # asks first
armlab train list               # the trainings with their IDs
armlab train status <id>        # step, loss, time and cost; also: logs and cancel
```

- Training uses the uploaded commit, not later local changes.
- The training stops at the time limit, finished or not. On a T4 with one 640x480 camera, batch
  size 8 ran at about 3.9 steps a second; more or larger cameras are slower.
- The model goes to a new private repository. Checkpoints are saved there every 10,000 steps,
  about 600 MB each.
- One training may cost at most 5 US dollars; change it with `max_job_usd` in
  [training.yaml](configuration.md).
- The Hugging Face login of the computer is passed to the training machine as a job secret, so it
  can read the data and save the model. arm-lab does not store it or show it, and starts nothing
  while `HF_DEBUG` is set, because the Hugging Face client would then print it.
- A training goes on when the panel, the agent or the computer is off. The Training page asks
  for news every 5 seconds while a training is open in the tab that has control (every 30 seconds
  otherwise, and while Hugging Face refuses or does not answer), and shows when the state was last
  confirmed.
- Click a training to see its page: how far it is, about how long it still takes, what it has cost,
  its settings and its log. The bar is full only when the training is done; in a continued training
  a thin line marks the step it went on from.
- The charts there show the loss and the L1 loss by step, on a log or a linear scale. The learning
  rate is a line of text unless it changes. The history is kept on this computer; what was missed
  while nobody looked is read from the training's log. A falling loss means that the model repeats
  the recordings better. It does not tell whether the arm will succeed.
- The time left is an estimate from the last printed losses, and is left out when the training has
  not moved on for five minutes. The cost is the run time by this computer's clock at the price of
  the start, without storage; the
  [billing page](https://huggingface.co/settings/billing) has the real one. A training that will
  not finish within its time limit at the current speed is marked, and so is one whose loss is no
  longer a number.
- **Not confirmed** means that Hugging Face did not answer the start. arm-lab looks for the job and
  never sends it again by itself. Until the state is clear this computer starts no other training
  for the account. After at least five to ten minutes without a trace of the job the training counts
  as failed, most likely never started. arm-lab goes on looking for it for a day, and says so
  before the next training is approved.
- **Done** alone does not prove that there is a model: the link appears once its files are found.

#### Train a model further

**Models** on the Training page lists finished models and trainings that were cut off after a
checkpoint was saved, also those started with arm-lab on another computer with the same Hugging Face account. Click one to
see its data, last loss and what it was started from. The panel does not run a model on the arm.

- **Continue training** goes on from the newest checkpoint with the same data and batch size. Give
  the new total of steps: 12,000 for a model with 6,000 steps trains 6,000 more. The dataset does
  not have to be on this computer.
- **Train on other data** starts at step 0 with what a finished model learned, on another uploaded
  dataset. The cameras, their sizes and the joints must be the same; a dataset that does not fit
  is refused before anything is paid.

Both are paid trainings with the same review, approval and cost limit as above. The result always
goes to a new private repository and the old model is not changed. In a terminal:

```bash
armlab train models                                  # models and their IDs
armlab train plan --from <id> --steps 12000          # continue; starts nothing
armlab train plan <name> --from <id>                 # train on other data; starts nothing
```

`armlab train start` takes the same options and asks before it starts.

- LeRobot always continues from the newest checkpoint in the repository. arm-lab reads it again
  right before the start and asks for a new review if the repository changed. Do not write to that
  repository until the training has loaded it.
- A training that was cut off before its first checkpoint cannot be continued.
- Trainings of other computers are looked for when the Training page is opened, at most every five
  minutes, as long as Hugging Face lists the job. Trainings started before arm-lab kept their
  settings with the job show up only on the computer that started them. One that this version
  cannot read is counted, not shown.

### Run a trained model on the arm

**Run** in the menu, or **Run on arm** on the page of a finished model. The arm must be the one the
data was recorded with, with the same calibration, camera names and camera sizes. The large button
is always the next step, with **Stop** beside it:

1. **Download** (once for each model, about 200 MB): the model, and the joint values of its
   recordings, both at the commits of the training.
2. **Load model**: it runs in a program of its own on this computer, on an NVIDIA GPU or an Apple
   chip when there is one. The arm does not move.
3. **Go to start**: the arm moves slowly to where the recorded episodes began (the middle of all of
   them). Before the first move after loading you are asked whether the space is free.
4. **Start**: the model moves the arm until the time is up. Set the time a little above the length
   of a recorded episode.
5. **It worked** or **It did not**: the page and the model's own page show "7 of 10 worked".

**Stop** and the end of the time hold the arm where it is, with the motors on. The emergency stop
(also Space) works as everywhere and does not wait for the model. The arm also stops by itself when

- the tab that has control is closed, reloaded or loses its connection, at once: nobody could stop
  the arm any more;
- the model's program ends, or answers with something that is not a movement;
- no fresh camera picture or no new plan arrives: the arm finishes the plan it has (up to about
  three seconds) and stops half a second later;
- a servo gets too hot, a voltage is wrong or a cable is loose, as in teleop.

No joint is sent anywhere faster than `policy_max_speed` in [safety.yaml](configuration.md), and
joint limits and `max_relative_target` apply as always. Recordings and background jobs wait while
a model runs.

Under **More settings**, *Look again every* is how often the model looks at the camera and plans
again: with 2.8 seconds it follows nearly all of each plan. Shorter times react sooner to an object
that moved. Try the first runs with an empty table, a short time and a hand near the power plug.

Only ACT models can run. On the mock device a practice model turns the base from side to side.

#### Compare models with an evaluation round

One good try says little about a model. On the **Run** page of the new panel (`/next`), **New round**
gives one to four models the same number of tries and keeps every result:

1. Choose the models, how many tries each one gets and how long a try lasts. With a real arm, mark
   that many places on the table and number them. **Hide which model is which** shows only "Model 1"
   and "Model 2" until the round is over, so that hopes do not decide what counts as a success.
2. For each try the panel says where the object goes. Put it there, press **Go to start** and
   **Start**, then **It worked** or **It did not** with the reason. On the real arm nothing moves
   without your press. A try that was spoiled can be marked **This try does not count** and comes
   again; so does a try whose model stopped because of a problem.
3. In the simulation the object is put in its place for you, the same places for every model.
   **Run all** does the remaining tries one after the other while the page is open, and the
   simulation says whether the object is where it belongs. **Stop**, an E-STOP, a lost connection or
   a problem ends it.

A round can be left and continued later; click a finished try to correct it. The report shows the
success rate of each model with the range the true rate is likely in, and for two models at how many
places one did better and whether that can be chance. With fewer than 20 tries for each model it is
only a hint. **Export CSV** and **Export JSON** save the round; the original is a file in
`evaluations` in the state folder. A simulated round belongs to its scene: after a change of the
scene or of the gripper's turn it cannot go on until that is changed back.

### Replay an episode in simulation

On a dataset's page, choose an episode under **Replay** and select **Replay in simulation**. This
works only while the simulated arm is on; the real arm is never moved by a replay. The Simulation
page then shows the episode, with **Stop** beside the next step:

1. **Go to start**: the arm moves slowly to the first pose of the episode.
2. **Start replay**: the arm gets the recorded goals again, at the speed they were recorded with, and
   holds its position at the end. **Go to start** plays it once more.

In an episode that was recorded in simulation the cube is put back where it was. The page says so
when something is different: another scene (then only the arm moves; the page says which scene to
choose), another version of the scene, a gripper that is turned differently, or
a cube that could not be put in its place. An episode of the real arm moves only the arm: its
objects are not in the simulation.

**Stop**, the emergency stop and the joint limits work as everywhere, and no joint is faster than
`policy_max_speed` in [safety.yaml](configuration.md). The arm also stops when the tab that has
control is closed or loses its connection.

### Copy to another computer over SSH

For your own GPU machine. Describe it once in `targets.yaml` and set up a key login from the
robot computer ([remote.md](remote.md#send-datasets-to-a-gpu-machine)). Then **Upload & copy → Review copy** on the
dataset's page, or `armlab send <name> --to <target>`. The transfer preview lists files
whose contents differ despite having the same size. After copying, arm-lab checks paths,
sizes and content with `sha256sum` or `shasum -a 256`. If neither is available, it records
a warning and marks the weaker POSIX `cksum` check in the transfer history. Missing,
damaged or extra files fail verification. Sending a dataset again
makes the copy match it, so files of deleted episodes do not stay behind (the same holds for a
Hub upload). The temporary frames and the repair trash stay behind. Windows always copies with
tar over ssh.

When the copy on the target holds files the dataset does not, replacing it removes them, and that
needs your approval: the panel shows the list and asks. `armlab send` on its own cannot ask, so it
stops and tells you to approve the transfer in the panel.

### Delete episodes

On the dataset's page, choose the episodes under **Edit → Delete episodes**: click their numbers
or type them, such as `2, 5-7` (from 1). It runs as a background job: LeRobot writes the remaining episodes to a new copy, the
copy is checked, and only then is the original moved to the trash. Datasets whose episodes share
video files (recorded by earlier versions) cannot be edited this way on the LeRobot 0.4 line.

### Activity

Long tasks run as separate processes, one at a time, at low priority, so teleoperation is not
slowed. The Activity page shows their state and output and can cancel them, the menu
shows how many are waiting or running, and other pages tell when one ends; `armlab jobs list`,
`logs <id>` and `cancel <id>` do the same. A running job goes on when the agent stops. No job
starts while a recording session is open (a queued job waits for it to close), and a dataset
with a job cannot be recorded into, deleted or repaired. `armlab send`, `dataset revision`, `dataset validate` and
`dataset repair` lock the dataset the same way while they run. Without a running agent,
`armlab jobs cancel` cancels a queued job directly.

### Recording quality and disk space

While a session runs, the panel shows how the last episode went: its frames and how many reused
the previous camera frame. An episode is marked with a **timing problem** when it has over 3%
fewer frames than its duration needs, or over 5% reused camera frames. The page of a dataset
says which episode it was and what was measured, and the **Edit** tab marks it.

The last episode also names joints whose recorded targets span at most 1 degree (1 unit for the
gripper). Dataset validation checks for a motionless arm or gripper, an arm that did not follow
the recorded commands, and exact copies of earlier episodes. These motion warnings appear in
Datasets and in `armlab dataset validate`; the dataset can still be used, continued and uploaded.
Whether a joint needed to move depends on the task. Review the warnings before removing episodes.

While an episode is recorded, its camera frames are stored uncompressed and encoded into video
afterwards: a 640×480 camera needs about 1.7 GB per minute of episode. The Record page shows the
free space, and an episode does not start unless there is room for two of them plus 1 GiB.

### If the power fails or a save fails

Every episode is written to its own files and flushed to the disk as soon as it is saved, so a
power cut, a crash or a killed agent costs at most the episode being recorded or saved. Afterwards,
on the computer that holds the dataset:

```bash
armlab dataset list
armlab dataset validate <name>
armlab dataset repair <name> --dry-run   # what would change
armlab dataset repair <name>
```

Repair keeps the complete episodes and moves the unfinished files to `<dataset>/.repair-trash/`;
it deletes nothing. If a damaged episode has complete ones after it, it changes nothing and says
so. When a save fails while the agent runs (a full disk, for example), the agent repairs the
dataset itself. Datasets recorded by earlier versions of arm-lab kept all episodes in shared
files, which are only readable after a normal end of the session: an interrupted one cannot be
recovered.

## Where the data goes

Each recording creates `<datasets.write_root>/<name>` (default
`~/.local/share/armlab/datasets/<name>`, on Windows `%LOCALAPPDATA%\armlab\datasets\<name>`). It is a normal LeRobot v3 dataset with the repo id
`local/<name>`, plus a file `meta/armlab.json` with the task, device, calibration identity,
software versions and where it was recorded (`source`: `real`, `sim` or `mock`; for a simulated arm
also the scene, and of each episode the seed of the cube's place and whether the cube ended in the bin; for a generated
one also `method`: `scripted`, and what varied in each episode). Datasets from before this was
written have no `source`. A recording never overwrites an existing dataset; **Continue recording**
only adds to it.

Next steps with LeRobot:

```bash
# look at a dataset
lerobot-dataset-viz --repo-id local/<name> --root ~/.local/share/armlab/datasets/<name> --episode-index 0

# train (see the LeRobot documentation for policy options)
lerobot-train --dataset.repo_id=local/<name> --dataset.root=~/.local/share/armlab/datasets/<name> --policy.type=act
```

Option names change between LeRobot versions (for example the video options moved under
`--dataset.rgb_encoder.*` in LeRobot 0.6); check `--help` of each tool. Datasets recorded with
either LeRobot line use the same v3 format.

## If the browser disconnects

The agent notices when no page has pinged it for `client_ping_timeout_s` seconds (default 5).
A page reload or a short tunnel drop is tolerated for 10 seconds.

| State | What happens |
|---|---|
| `IDLE` | Nothing |
| `TELEOP` | Continues, since a person is at the leader arm |
| A model runs | The arm stops at once and holds its position; a reload counts too |
| Recording | The episode being recorded is discarded (nobody was watching it) and the dataset is closed with the episodes already saved |
| `SAVING` | Finishes |

The agent keeps running. Open the panel again to see the current state.

## First run with real arms

Go through this once on each new computer, with the follower's power supply within reach:

1. `armlab doctor` shows no problem, including both ports and both calibration files.
2. Connect. Both arms show plausible voltages (follower about 12 V, leader about 5 V) and the
   calibration check matches. A warning about swapped ports or a USB adapter that does not match
   `usb_serial` means the cables are crossed: fix that before anything else.
3. Start teleoperation and move the leader slowly. The follower follows, the panel shows a loop
   rate close to 60 Hz, and Stop and the emergency stop (Space) both halt it at once.
4. Save a rest pose, move away, and use **Go to rest pose**.
5. Record two short episodes, then open the dataset with LeRobot ([Where the data goes](#where-the-data-goes)).
6. `armlab stop` (or Ctrl-C) parks the arm before the agent exits.

## Stopping the agent

`Ctrl-C` in `armlab serve`, or `armlab stop` for a background agent. Stopping closes an open dataset (a
running save may take minutes; `armlab stop` waits up to 330 s) and
parks the arm first when a valid rest pose is saved; without one, the arm is held and then goes limp. `armlab stop`
asks the agent over its local API, so this works the same on Linux, macOS and Windows. Do not kill the process
yourself (SIGKILL, Task Manager's "End task") while an arm is powered: it then exits without parking.

## Measuring control-loop timing (`armlab benchmark`)

`armlab benchmark` reads raw tick samples from the agent's bounded ring buffer and summarizes each
phase (`idle`, `teleop`, `recording`, `saving`) without sending control, recording or delete commands:

```bash
armlab benchmark --out mock.json                       # temporary mock agent (simulation: true)
armlab benchmark --attach --port 8000 --duration 60 --warmup 10 --out run.json
armlab benchmark --compare before.json after.json
```

Without `--attach`, the command starts an isolated mock agent in a temporary directory on a free
port and cleans it up on exit (including `Ctrl-C`, which writes a partial `truncated: true` report).
With `--attach`, drive the phases yourself from the panel; `armlab benchmark` only opens a paired
read-only viewer tab. `--compare` refuses reports whose device, camera, preview or simulation
settings differ.
