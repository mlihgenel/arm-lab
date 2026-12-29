# Usage

Start the agent to open a paired panel. The default port is 8000.

```bash
armlab open                    # the device you used last, or a list to choose from
armlab serve                   # your default device, in this terminal
armlab serve --device mock     # no hardware
```

`serve` opens a paired browser tab when a display is available. After `armlab start`, or when
using `serve --no-open`, run `armlab panel` to open a tab. Pass `--port` when serving on a
non-default port. From another computer, use `armlab connect` ([remote guide](remote.md)).

One tab at a time runs the robot and changes datasets. A page that opens takes control by itself
when no other tab has it; otherwise the top bar says **Another tab has control** and the page can only
look. To hand over, choose **You have control → Release control** in the one tab and **Take control** in
the other. If
the live connection drops, the same tab can recover control after reconnecting unless another
operator has taken it. Any paired tab can send **E-STOP**, even
while its live status connection is reconnecting. A disconnected network can still prevent
delivery, so check the confirmation.

**The old panel** is still at `/old` in this version, for example `http://127.0.0.1:8000/old`, and
will be removed in the next one. This guide describes the new panel. Bookmarks of the old pages open
the matching new ones.

## Panel tour

The menu chooses the page; the bar at the top, with the emergency stop, is on every page.

| Page | What is there |
|---|---|
| Home | The next step to take, the state of the arm, how far you are, and your newest datasets and trainings. Without a connection the large 3D arm is only a drawing: turn it with the mouse, let it **Wave** or **Dance**, or press **Stand still**. While an arm is connected it shows that arm's pose |
| Operate | The real or the simulated arm: a large 3D view or camera, the arm buttons, joints and what is not ready |
| Record | The recording form, or the running session, with the same picture of the arm |
| Run | A finished model drives the arm, and evaluation rounds that compare models |
| Datasets | What you have; one dataset's checks, details and actions; the episode viewer |
| Training | Your trainings on Hugging Face and their models; two to four trainings can be compared |
| Scenes | What stands on the simulated table: use, check, copy and edit scenes |
| Activity | Uploads, copies, merges and other background work: progress, output and cancel. **History** lists what this tab did |
| Diagnostics | What is wrong and where to go on, measurements, installation checks, calibration and the log |
| Settings | See [Settings](#settings) |

A computer without a device starts on the simulated arm. **Set up your arms**, on Home and in
**Settings → Arms**, finds the USB port of each arm, the cameras and the calibration, and saves the
device. Later the same section calibrates one arm alone, or changes the ports and cameras, with the arms
disconnected. While an arm is being calibrated it is limp: hold it. No arm moves
by itself.

The address keeps the page (for example `#/record`), so reloading stays there. Changing pages
never sends a command to the robot, and a running recording continues.

### Top bar

- **State of the arm**: such as *Not connected*, *Connected*, *Teleop*, *Recording* or *Emergency
  stop*. If the connection to the agent drops, it says so and the panel reconnects.
- **Disconnect** is beside it while an arm is connected.
- **Simulation / Real arm** on Operate, Record and Run ([Simulation](#simulation)).
- While a recording session runs, the other pages show its episode; click it to go to Record.
- **E-STOP** stops motion at once and locks all motion commands. Press the **Space**
  key anywhere on the page (except in a text field) for the same effect. The button shows whether the
  agent confirmed it; an unconfirmed stop is sent again up to three times, and "Not confirmed"
  means: press again or cut the power. **Unlock** releases it; the arm is
  never moved automatically afterwards. By default the arm holds its
  position with torque on (`estop_mode: hold`, [configuration.md](configuration.md#safetyyaml)).

### Drive the arm (Operate)

The large button is the next step: **Connect**, then **Start teleop**. **Stop** has its own place
beside it and never moves. Right after the large button changes it takes no click for 0.8 seconds, so a
double click on **Connect** cannot start teleop.

| Button | What it does |
|---|---|
| Connect | Opens the buses and checks ports, voltage and calibration. The motors switch on and hold the arm where it is. LeRobot loads on the first connect |
| Start teleop | The follower first moves smoothly to the leader's pose, then follows it |
| Stop | Ends teleop (the arm holds its position). During an episode it is called **Stop and discard**: it ends the recording without the running episode |
| Save rest pose | Stores the follower's current pose as the rest pose, after a question |
| Go to rest | Moves smoothly to the saved rest pose |
| Disconnect | Asks how the arm should let go: **Move to rest, then disconnect**, or **Let go and disconnect**, which drops it where it is. The first one needs a rest pose and is not offered after an emergency stop or an error |

The rest pose is saved per device. If the calibration changes afterwards, the pose no longer counts;
save it again.

- **The picture.** Choose the 3D view or a camera as the large picture, or show all in a **Grid**. The
  3D view shows the arm; where the leader is stands in **Joints**. Drag to turn it, Shift-drag to
  slide, scroll to zoom, or choose **Home**, **Front**, **Side**, **Behind** or **Top**. It is drawn in your browser from joint values, so it costs the robot
  computer little.
- **Joints** lists the follower, the leader and the difference for each joint (degrees from the middle
  of the calibrated range, gripper 0 to 100). A mark shows the rest pose. Differences from 5 on are
  marked.
- **Ready** names what is wrong, such as a silent camera or a hot servo, with **Reopen** for a camera
  that can be opened again. It also shows whether the motors are on and the rate of the control loop.
- **Live view** sets the pictures per second (off, 2, 10, 15, 30) and the width (320 or 640 pixels) of
  the first camera, and opens one picture in a new tab.

About the live view:

- The rate is an upper limit. A slower camera sets the pace.
- Lower rates and 320 pixels cost less CPU and bandwidth. 30 fps needs roughly three times the
  bandwidth of 10 fps. Pick 10 or 2 fps on a slow link or when the CPU of the device is busy.
- The choice does not affect recorded datasets. It returns to the values in **Settings → Picture** when
  the agent restarts.
- During recording the live view follows **Settings → Picture → While recording**.
- If the live view stalls, the panel removes the stale picture. Recording can continue if the
  camera still captures.

### Settings

Each section is saved by itself, and says before you save whether the arm must be disconnected.

| Section | What is there |
|---|---|
| General | Theme, 3D graphics, sounds and the page the panel opens on. Kept in this browser |
| Storage | The folder for new recordings, more folders to read, and the trash |
| Recording | Recorded frames per second, and making the video while recording |
| Picture | Rate, width and quality of the live view, also while recording |
| Accounts | The Hugging Face login of the agent's computer |
| AI apps | Keys for Claude, Codex and others: see [Connect an AI app](#connect-an-ai-app) |
| Training | The most that one training may cost |
| Computers | The SSH computers of `targets.yaml` (read-only) |
| Arms | The port and calibration of each arm, **Calibrate**, **Change ports or cameras** and **Change device** |
| Safety | The thresholds of `safety.yaml` (read-only) |

### Diagnostics

The lines at the top say what is wrong and lead to the part that measures it. **Copy report** makes a
text for a helper; names, folders, addresses, serial numbers and tokens are taken out as far as they can
be recognized, so read it before you send it. Bookmark a part directly, for example
`#/diagnostics/cameras`. The charts show the last minute.

- **Arms** shows ports, supply voltage and servo temperatures with the warning and stop levels from
  `safety.yaml`, readings that cannot be right (see [configuration.md](configuration.md#safetyyaml)), and
  the **Calibration**: which values of the file and the motors differ. If they differ the arm is
  not moved. **Write the file to …** writes the file's calibration to the motors, after a question. The
  motors of the follower let go meanwhile, also when only the leader is written: hold the arm or bring
  it to rest first. The agent reconnects afterwards.
- **Cameras** shows picture age and recording readiness for each camera.
- **Control loop** shows timing, unevenness and how long the last emergency stop took.
- **Computer** shows processor and disk measurements. **Installation checks** below shows the last
  result; **Run checks** makes a new one.
- **Connection** shows the way to the agent and back, and the number of open panels.
- **Log** is what this tab saw since it was opened. The full log is in `~/.local/state/armlab/logs`
  (Windows: `%LOCALAPPDATA%\armlab\logs`); `armlab logs` shows it.

Messages name common failures: swapped ports, a calibration that does not match, low voltage, a servo
that is too hot, a lost link.

## Simulation

`make start` brings the simulation; with pip it is the `sim` extra ([install.md](install.md#with-pip)).

Choose **Simulation** in the top bar of Operate, Record or Run. A connected real arm is asked for first:
it stops teleop, goes to its rest pose and lets go (or lets go where it is), and then the simulated arm
connects. **Real arm** leads back; the real arm never connects by itself. You can also start with
`armlab start --sim`, `armlab serve --sim` or `armlab open --local --sim`. The follower is then
virtual and the configured leader stays. A new `armlab start` uses the real arm again.

The leader does not have to be plugged in. Without it the simulated arm connects all the same, and you
move its joints with the sliders, try models and replay episodes; teleop and recording need the leader.
Plug it in at any time and press **Connect the leader**: the objects on the table stay where they are.
A real arm never connects without its leader.

For a mock leader, use `--device sim` with `serve` or `start`,
or `armlab open --local sim`; that device has no real arm to switch to, and its leader stays still.
Models trained with recordings of the real arm can be tried in the simulation too.

An agent in the other mode must be stopped before a command opens the requested mode. Restarting a
running simulation retains that mode. Hardware setup is not available in simulation.
`armlab doctor --sim` checks the simulation profile. The `--sim` flag is for local agents.
**Without a leader arm**, connect the simulated arm and move its joints with the sliders under
**Joints**: drag one, or use the arrow keys. No joint goes faster than 90° a second, or past what the
arm can reach. Stop, or Space for the emergency stop, holds it at once, also while you still drag. The
sliders are there while nothing else moves the arm. A real arm has none: it is moved with the leader.

The simulated arm follows its goals about 0.1 s late, as a real SO-101 does; Stop and the emergency
stop are not late.

**Simulated table** on Operate, Record and Run has what belongs to the table:

- **Scene**: what is on it. Built in are **Cube** (a cube and a bin) and **Pencil** (a pencil and a
  holder); scenes of your own are in the same list. A connected simulated arm lets go, gets the scene
  and connects again, and the choice is kept. In a terminal: `armlab start --sim --scene pencil`.
- **Reset scene** puts the objects in a new place for another try, also during teleop; the arm stays
  connected and does not move.
- **Put the arm back** starts the simulation again, for an arm that is stuck on something.
- **Turn gripper 90°**: press it until the simulated gripper points like your leader's handle. Where a
  wrist reads zero depends on how the arm was held during calibration; the choice is kept, and joint
  values do not change.

The first camera is the one on the gripper, a second one sees the whole table. The table and its objects
are also drawn in the 3D view as they move. If the simulation stops, unlock if needed, then press the
large button to start it again.

### Scenes of your own

**Scenes** lists the scenes with **Use**, **Edit**, **Check**, **Duplicate** and **Move to trash**. **New
scene** makes one in three steps and opens it in the editor, where things are placed with the mouse or
the keyboard. **Stays in its place** makes a thing an obstacle, and **Lights** has up to four
lamps: switch them on and off, and drag them in the view. **Check** tries whether the task can be done; nothing is recorded in a scene whose check
says that it cannot. A scene is a file, described in
[configuration.md](configuration.md#scenes-of-your-own).

### Record in simulation

The **Record** page works in simulation as with a real arm, and needs LeRobot
(the `lerobot` extra). Before every episode, a repeated one included, the objects get a
new place by themselves; you see it before you start the episode, and **Reset scene** gives another one.
If no place is free the episode does not start: move the arm away and try again. Only the pictures of the
simulated cameras are recorded, whichever view is on screen. The dataset has the same structure as one
from a real SO-101 and is marked **Sim** in Datasets. Simulated and real episodes cannot be recorded into
one dataset, and a simulated one is only continued in the same scene (the dataset keeps its name) and
with the same gripper turn. An episode during which the simulation ran at less than 95% of real time is
marked with a timing problem.

The page says **The object is in its place** once it has lain there, let go and still, for half a second.
What it says when the episode ends is the episode's result; an object that falls in later does not count.
The dataset's page tells how many episodes succeeded. With **Keep only successful episodes** an episode
that ends without it is not saved: you record it again, with the object in a new place, until the number
of episodes you asked for is reached.

### Make episodes without a person

The simulated arm can do the task by itself, faster than in real time, and make a new dataset: press
**Make episodes** at a scene on the **Scenes** page, or use a terminal:

```bash
armlab sim generate --name <new name> --episodes 60 --seed 1                 # pencil and holder
armlab sim generate --name <new name> --episodes 60 --seed 1 --scene cube
armlab sim generate --name <new name> --episodes 60 --scene <a scene of yours>
```

It needs LeRobot and the simulation packages. The work is a background job in a simulation of its own: the
arm on **Operate** does not move. Before the command in the terminal, disconnect the arm; from the
panel the job waits until it is. The terminal and the **Activity** page show how many episodes there are, how many tries were kept, why
the others were not and, after three episodes, about how long it still takes. An episode takes about
6 s and 1 MB for each camera on a MacBook Air M1.

In a scene of yours the way is looked for anew in every episode, with the weight and friction of that
episode, and tried before it is recorded. Your lamps and colours only change a little, and the dataset
keeps a copy of the scene as it was when you started the job. If 20 tries in a row fail, the job ends and
says why the last one did.

- Each episode has another place and speed. `--variation all` (the default) also changes the camera's
  position a little, light, colours, friction and weight; `look` leaves out friction and weight, and
  `place` changes only place and speed. In built-in scenes the same options and seed make the same
  movements; in a scene of yours the path is planned anew within a time limit, so another computer
  may choose a different way.
- An episode is kept only if the object ends in its container, the movement and the physics are
  plausible, and the object is in the first picture of the gripper camera. After three tries per wanted episode (at
  least 20 in all) the job stops as failed, and the dataset keeps what there is.
- The gripper is turned as saved with **Turn gripper 90°**; `--gripper-turn` changes it for this dataset.
  The cameras, their size and the dataset folder are the device's (`--device`).
- **Cancel job**, Ctrl-C or a full disk keep the saved episodes as a valid dataset. If the computer stops
  in the middle, run `armlab dataset repair <name>`.
- While an arm is connected in the panel, real or simulated, the job waits. It goes on when the arm is
  disconnected.
- Nothing can be added to a generated dataset, and an existing one is never written over. To train on
  it together with others, merge them.

### Replay an episode in simulation

On a dataset's page, choose an episode under **Play on the simulated arm** and press the button of the
same name. This works only while the simulated arm is on; the real arm is never moved by a replay.
Operate then shows the episode, with **Stop** beside the next step:

1. **Go to start**: the arm moves slowly to the first pose of the episode.
2. **Start replay**: the arm gets the recorded goals again, at the speed they were recorded with, and
   holds its position at the end. **Go to start** plays it once more.

In an episode that was recorded in simulation the objects are put back where they were. The page says so
when something is different: another scene (then only the arm moves; the page says which scene to
choose), another version of the scene, a gripper that is turned differently, or
an object that could not be put in its place. An episode of the real arm moves only the arm: its
objects are not in the simulation.

**Stop**, the emergency stop and the joint limits work as everywhere, and no joint is faster than
`policy_max_speed` in [safety.yaml](configuration.md). The arm also stops when the tab that has
control is closed or loses its connection.

## Recording

Fill in the form on the Record page:

| Field | Meaning |
|---|---|
| New dataset / Add to one | A new dataset, or more episodes for a finished one that was recorded here. An imported or merged one does not take new episodes |
| Name | Lowercase letters, digits, `_` and `-`, at most 64 characters, starts with a letter or digit |
| Task | What the arm does, in one sentence of at most 200 characters. It is stored with the dataset, and a model reads it |
| Episodes | 1 to 500 |
| Length | 1 to 600 seconds for each episode |
| Countdown | 0 to 10 seconds before each episode; 0 turns it off |
| Show each episode before it is saved | You see the episode and keep it, or record it again |

What a recording still needs is listed below the form, where possible with the button that solves it.
**Rehearse** starts teleop and counts the length of one episode without recording, then asks whether it
was enough.

Press **Start recording**, also while teleop runs: the arm then holds still until
the dataset is open. The follower moves to the leader's pose, then you pace the episodes with the large
button:

1. **Start episode N**: press it when the table is prepared.
2. **Start now** skips the countdown.
3. **End episode** ends it before its time is up. **Redo** discards it and starts it again, after a question.
4. **Keep** or **Redo**, if you chose to see each episode before it is saved.
5. While the episode is saved, the follower keeps following the leader. **Queue next** starts the next
   episode as soon as saving ends.

Keyboard shortcuts on the Record page (not while typing in a field). Space works on every page:

| Key | Action |
|---|---|
| Enter or Right arrow | The large button: start, skip the countdown, end, keep, queue |
| Left arrow | Redo the episode |
| Esc | Finish the recording (asks first). Esc also closes an open question |
| Space | Emergency stop (anywhere outside a text field) |

**Finish recording** saves the running episode if it is at least 1 second long, and closes the
dataset. **Stop and discard** ends the recording without the running episode. The loudspeaker in the form
turns the sounds for the countdown and the end of an episode on or off.

When the recording ends, the page shows how many episodes the dataset now has, and leads to it, to
more episodes or to a new recording.

If the camera stops during an episode, that episode is discarded and the session stays open; episodes
already saved are kept. Record the episode again once the picture is back. A
new episode does not start while a camera sends no pictures.

The agent reopens a camera that went silent by itself, without touching the arms: teleoperation
goes on meanwhile. If it cannot, it tries again after 2, 5, 10 and then every 30 seconds, and
**Reopen** tries at once. Further cameras come back in the same way, but while a
recording is open only when you press **Reopen**. A camera that drops repeatedly usually has a bad cable.

## Datasets

The page lists the datasets of the folder for new recordings (writable) and of the other folders in
**Settings → Storage** (read-only). It sums up what you have, and searches in names and tasks. Click a
dataset for its checks, details and actions. Each has one state:

- **Recording**: a recording session is open.
- **Unfinished**: the session ended without closing the dataset, or the episode counters do
  not match. Run `armlab dataset repair <name>` before you train on it.
- **Problem**: something needs a look, from episodes with uneven timing or a joint that never moved to a
  dataset that is not consistent. Its page shows what was found, and
  `armlab dataset validate <name>` lists everything. A link to a folder outside the configured ones is
  shown like this too: use the original dataset.
- **On the Hub**: this copy is the one that was uploaded to Hugging Face
  ([Check a dataset revision](#check-a-dataset-revision)).
- **Ready**: complete; not uploaded, or changed since.

A button that cannot be used says why.

Every dataset is checked when its session closes: episode and frame counts, joint values that are
not numbers, and the number of frames in every video. A video with more frames than its episodes
is how datasets recorded before the re-record fix show that problem.

### Watch the episodes

**Look at episodes** plays the recorded episodes of a dataset: the video of every camera, the arm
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

Select a dataset on the Datasets page. If several have the same name, check the folder in the details
before sending or editing. If the folder disappears or is replaced, select the intended dataset again.
For a linked folder, add the original parent folder in **Settings → Storage** and select the original.

- **Record more** adds episodes to it (a closed or repaired dataset of this computer's
  writable folder). The agent refuses when the frame rate, the robot, the cameras or the
  calibration differ from the dataset's, so one dataset never mixes setups. The task may differ.
  It also refuses a dataset without episodes, or one whose episode count disagrees with
  arm-lab's own record of it (run `armlab dataset repair <name>` first). A recording session that
  saved no episode does not leave an empty dataset behind.
- **Move to trash** moves it to `<datasets folder>/.trash/`. Nothing is removed from the disk until you
  empty the trash, here or in **Settings → Storage**:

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
A merged dataset cannot be continued: record a new one and merge that.

arm-lab's record of the new dataset (`meta/armlab.json`) names the originals and, for every episode,
which original and which source (real, simulated or mock) it is from. This stays right when episodes
are deleted, and goes along when the dataset is uploaded or copied, without the originals' names.

Real and simulated datasets can be merged. The summary then counts frames, because training picks
frames: "15 real + 60 simulated episodes, 80% of the frames are simulated." A model of such a dataset
starts where the real episodes began and is checked against the real arm's calibration, so that
calibration must be known. If only some of the datasets say where they were recorded, say it for the
others with `--source <name>=real` (or `sim`, `mock`); it is never guessed.

In the panel, tick two or more datasets on the Datasets page and press **Can they be merged?**. The
panel says whether they fit together and why not, and asks where a dataset was recorded when that is
not written down. **Merge…** asks for the new name; the work continues in Activity, where it
can be cancelled. Nothing is checked or merged while a recording is open or a model drives the arm. A
merged dataset with real and simulated episodes is marked **Mixed**; its page names the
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

The dataset's page uses cached file hashes and local metadata. **Matches the verified upload**
means the local files match the recorded upload. **Local changes since upload** can also mean a
file's size or modification time changed. **Not verified** appears when the
cache or upload record is missing. Run the revision command above to refresh the cache.

Opening the list makes no Hub requests. The operator can choose **Check on Hub**
to compare the repository's current branch head and visibility with the recorded upload.
The page shows the time of the last check. **Could not reach Hugging Face** means the remote state
is unknown, even if the local files still match.

### Upload to Hugging Face

Sign in once on the computer that holds the datasets (the robot computer). In the panel, open
**Settings → Accounts** and check the computer name, which matters when you use a tunnel. Then:

1. Choose **Sign in**. The panel shows a short code. **Copy the code** and choose **Open Hugging Face**.
2. Sign in to your account there, paste the code and approve. The code is good for a few minutes.
3. Close that tab. The panel shows your account by itself.

Hugging Face sends the token straight to that computer, where the Hugging Face client saves it for
every program. arm-lab never asks for the token and the panel never sees it. Only the tab in
control can sign in, and only that tab sees the code. An earlier login stays saved beside the new
one. `hf auth switch` goes back to it.

This login renews itself about a day before its 30 days are over. A training sends its model with
the login of its start, so arm-lab refuses one that might still run at the renewal: sign in again
first, or choose a shorter time limit.

If the panel shows a command instead of the button, its Hugging Face client has no such sign-in: run
`hf auth login` in the LeRobot environment of that computer and choose **Check again**. A fine-grained token with write access to your own
repositories is enough. A login from the `HF_TOKEN` variable is used before a saved one and can only
be changed where the variable is set.

**Sign out** removes the login in use from that computer, for every program, and the Hugging Face
password saved in git. Other saved logins and trainings that already run are not touched. Signing in
or out waits for uploads, downloads and training starts of the panel, but does not see an
`armlab send --hub` that runs in a terminal.

On the dataset's page, **Upload / Send** starts a job with the repository
`<your user>/<name>`, private unless you say otherwise. A public dataset shows your camera video
to everyone. **Review upload** shows the account, destination and visibility before you approve.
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
same ID; **Copy** takes the full one. Keep this ID to identify
the uploaded data. Updating the dataset card can advance the branch separately.
Previewing another upload to the same repository checks the expected branch head and
visibility again. A failed upload or verification leaves the previous upload record intact.

### Train on Hugging Face Jobs

An uploaded dataset can be trained on a rented Hugging Face GPU. This is paid: the account needs
credit ([billing](https://huggingface.co/settings/billing)), and the login needs the right to
write repositories and run Jobs. The policy is ACT, with LeRobot 0.7.1 and no package newer than a
fixed date.

On the Training page choose **New training** and a dataset, or open the dataset on the Datasets
page and choose **Train**. Choose a length, or **Custom** for your own steps, batch size and time limit,
and the GPU, then **Review cost**. The review shows the account, the exact data commit, the new model repository and the most it can cost: the whole time limit at the current price. Storage
on Hugging Face is not included. Nothing is started before you press **Start, at most $…**. If the price,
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
- Click a training to see how far it is, about how long it still takes, what it has cost,
  its settings and its log. The bar is full only when the training is done.
- The charts there show the loss by step, on a log or a linear scale, and a second value of your
  choice, such as the L1 loss or the learning rate. Tick two to four trainings in the list and press
  **Compare** to see their losses in one chart and what differs in their settings. The history is kept on this computer; what was missed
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
see its data, last loss, tries and what it was started from. **Run it** opens it on the Run page.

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

**Run** in the menu, or **Run it** on the page of a finished model. The arm must be the one the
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

Under **More settings** you choose how often the model looks at the camera and plans
again: with 2.8 seconds it follows nearly all of each plan. Shorter times react sooner to an object
that moved. Try the first runs with an empty table, a short time and a hand near the power plug.

Only ACT models can run. On the mock device a practice model turns the base from side to side.

#### Compare models with an evaluation round

One good try says little about a model. On the **Run** page, **New round**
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

#### Test models automatically in simulation

Press **Test in simulation** on the **Run** page or on a finished model's page to test one or two
downloaded models automatically in the background:

- Choose a built-in or user scene, one or two downloaded models, and how many starting places each
  model gets (default 20, up to 50).
- The test runs as a background job under **Activity**, without connecting to or moving the arm on
  **Operate**. While any arm is connected, the job waits and resumes once it is disconnected.
- Development tests always use the same fixed sequence of places from a dedicated test range (only
  final tests draw 50 fresh places), on a steady virtual clock with a fixed 100 ms simulated answer
  delay so runs and computers stay comparable.
- The finished round is marked **Tested automatically** and cannot be edited or driven from the
  live dock. When the scene varies the starting position, the report breaks results down by starting
  area for each model; if a job is cancelled or stops early, completed tries are kept and marked
  **Not finished** without a comparison verdict. It also says in how many tries the object was not
  in the first picture, where a model cannot see what to take.
- Automatic test tries are kept separate from a person's tries on the arm, and success in simulation
  does not tell whether a model works on a real arm.

### Copy to another computer over SSH

For your own GPU machine. Describe it once in `targets.yaml` and set up a key login from the
robot computer ([remote.md](remote.md#send-datasets-to-a-gpu-machine)). Then **Upload / Send → Another computer (SSH)** on the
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

On the dataset's page, press **Delete episodes…** and click their numbers
or type them, such as `2, 5-7` (from 1). It runs as a background job: LeRobot writes the remaining episodes to a new copy, the
copy is checked, and only then is the original moved to the trash.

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
says how many episodes have one, and the episode viewer marks them.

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
software versions and software versions and where it was recorded (`source`:: `real`, `sim` or `mock`; for a simulated arm
also the scene, and of each episode the seed of the cube's place and whether the cube ended in the bin; for a generated
one also `method`: `scripted`, and what varied in each episode). Datasets from before this was
written have no `source`. A recording never overwrites an existing dataset; **Record more**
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
4. Save a rest pose, move away, and use **Go to rest**.
5. Record two short episodes, then open the dataset with LeRobot ([Where the data goes](#where-the-data-goes)).
6. `armlab stop` (or Ctrl-C) parks the arm before the agent exits.

## Stopping the agent

`Ctrl-C` in `armlab serve`, or `armlab stop` for a background agent. Stopping closes an open dataset (a
running save may take minutes; `armlab stop` waits up to 330 s) and
parks the arm first when a valid rest pose is saved; without one, the arm is held and then goes limp. `armlab stop`
asks the agent over its local API, so this works the same on Linux, macOS and Windows. Do not kill the process
yourself (SIGKILL, Task Manager's "End task") while an arm is powered: it then exits without parking.

## The assistant in the panel

Tell the arm what to do, and see it do it: **Operate**, **Record** and **Run** have the tabs **Assistant**
and **Controls** on the right. *"Put the cube in the tray."* *"Why did my last test miss?"* *"Make 50 more
episodes where it missed."*

1. Run `armlab assistant setup` on the computer where arm-lab runs. It installs the assistant and asks for
   an API key of [Anthropic](https://platform.claude.com/), which costs money by use. The key stays on that
   computer; the panel never shows it or asks for it. `armlab assistant setup --new-key` replaces it.
2. Open **Operate**. The box at the bottom stays under both tabs. With the panel hidden, one line at the
   bottom right opens it again.

- **It moves only the simulated arm, and only after you allow it.** It asks in the chat; the switch is
  also under **Controls**. **Stop** in the chat ends its answer and what it moves, and so does writing
  "stop". While it moves the arm, Space in an empty box is the E-STOP; in a box with text press Escape first.
- **Cards wait for you.** New episodes, tests, changes of a scene and trainings do not begin before you
  press the button. **See the price** on the card of a training opens the usual form: it starts only
  when you approve the price there.
- **Steps can be opened** to see what they were about, or why one did not work.
- **Never write a key or a password into the chat.** Keys of Hugging Face, Anthropic, OpenAI and arm-lab that
  are pasted anyway are taken out before anything is kept or sent; make a new one all the same.
- **Ask the assistant** at a dataset, a training or a round writes a question into a new chat. You send it.
- **Open in a window** takes the chat out of the panel, so that it stays with you on every page. Pull it by its
  title, change its size at the corner; a double click on the title puts it back in its first place. **Make it
  small** leaves a bubble that shows what the assistant does or asks. **Put it back in the panel** ends the window.
  On a phone the bubble opens the chat from below.
- **About: …** over the message box names what is open on the page: a dataset, an episode, a training, a scene or a
  test. It goes along with your message, so "is this ready to train?" is enough; only its page and name are sent,
  never what stands on the screen. **×** leaves it out of the next message.
- Ask it to open a page, such as "open my last training". It opens in your tab only, and never while something there
  is not saved or a recording goes on: then the link stays in the chat.
- Chats are kept on the computer of the agent. **Earlier chats** opens and deletes them.

**Settings → AI apps → Assistant in the panel** has the model, the most it may cost a month ($10 at first)
and whether it may see pictures of recordings (off at first). The sum in the chat is an estimate from the
prices of the day named there; the bill of Anthropic counts. What you write and what the tools answer goes to
Anthropic, as described under [Connect an AI app](#connect-an-ai-app).

## Connect an AI app

Your own Claude Code, Claude Desktop or Codex can look at arm-lab and build simulated scenes for you:
*"Is anything running?"*, *"Put a red cube and two obstacles on the table, the cube goes into the tray."*
It builds things that have no ready-made shape out of parts, such as a hammer or a key, and changes the
table and the light: *"Make it dim, with one warm lamp from the left."*
arm-lab needs no key of an AI company for this, and nothing happens unless you ask your app.

1. In **Settings → AI apps** give the app a name, choose what it may do and press **Make a key**.
   **Look** reads and checks scenes. **Look and act** also saves scenes, and moves the simulated arm
   while you allow it, and leaves suggestions.
2. Copy the command for your app and run it on the computer where the app is. It needs
   [uv](https://docs.astral.sh/uv/). With an arm on another computer, `armlab connect` has to stay open,
   and the command names the address of its tunnel.
   **Claude Desktop** has no command. Quit the app, put the `arm-lab` entry into `mcpServers` of its file
   `claude_desktop_config.json`, beside what is there already, and open the app again. The file is in
   `~/Library/Application Support/Claude` on macOS and in `%APPDATA%\Claude` on Windows. When it says that the server could not start, write the full path of `uvx` in place of `uvx`:
   `which uvx` in a terminal shows it (on Windows `where uvx`).
3. Ask something. The scene that it saves is on the **Scenes** page with the name of the app, and you
   choose it on the **Operate** page.

Ask for changes while the scene is open: the editor shows each version a moment after the app saves it,
and **Undo** brings back the one before. If you have unsaved changes yourself, it asks which version to
keep. On **Operate** a simulated arm that is connected keeps its scene until you press **Use the new
version**.

| It can | It cannot |
|---|---|
| Say how the arm is, and what is recorded, trained and running | Move or connect a real arm, clear an E-STOP |
| Check a scene, with a picture, and save it under a new name | Change settings, delete, upload |
| Change a scene of yours, only from its newest version | Start or cancel a training or spend money |
| Stop the arm (**Stop**, not the E-STOP) | Move single joints, or the simulated arm when you did not allow it |
| Move the simulated arm while you allow it | |
| Suggest a training or episodes to look at, for you to decide | |
| Make new datasets of simulated episodes | |
| Test downloaded models automatically in simulation | |

What a tool answers goes to the company behind your AI app: the names of datasets, scenes and tasks,
numbers, the notes of your tries, the log of a training when it asks for it, and pictures of the simulation.
If you switch on **Let it see pictures of recordings** when making a key, the app can use
`episode_look` to see up to eight pictures from one episode at a time. The permission is off by
default. Pictures go to the company behind the app and may show people and the room. The app
can suggest what it saw, but you decide the outcome. No tool gives live camera pictures, full recorded
videos or serial numbers. The folders of arm-lab, your home folder
and known kinds of tokens are taken out of every text. What you or a training program wrote in other words
is not recognised: do not put secrets into the name of a dataset, a task or a note.

**Activity → AI calls** lists the last 200 calls. Delete a key to end its access at once; when its app is
moving the simulated arm, the arm stops.

**Stop** is for every key, also while you record: as with the button, the take in progress is discarded, and
finished episodes stay.

If an app gives up before a long answer is there (comparing large datasets takes up to five minutes), give it
more time. Codex waits 60 seconds unless `~/.codex/config.toml` says otherwise:

```toml
[mcp_servers.arm-lab]
tool_timeout_sec = 330
```

After an update of arm-lab, connect the server again in your app (in Claude Code: `/mcp`), so that it reads the
new list of tools.

### Let it move the simulated arm

*"Put the cube in the bin."* *"Play episode 3 of pick-cube."* *"Run my last model for 20 seconds."*

Select the simulation and switch on **Operate → AI apps → Let AI apps move the simulated arm**. The
switch is there once a key may **Look and act**. While an app moves the arm, every page says which one,
with a **Stop** beside it.

- Ask to change the light or add an obstacle to the live table. The assistant checks a temporary
  copy before showing it. Use **Put it back**, or approve its card to keep the scene. Recording and
  testing require a saved scene.
- Putting something away is worked out for how the table is now, and tried in the simulation first. When
  no way works, the arm stays still and the app says why. It takes 10 to 40 seconds. Thin things, such as
  the pencil, now and then still fall beside the container; the app sees that and says so.
- An app can connect the selected simulation, switch to a saved scene, and run a downloaded model in
  the scene where it was trained, when the training scene is known. For example, ask it to "pick my best
  downloaded model and run it in its own scene". It connects without a physical leader; a person can add the leader
  later. Only a person releases a connected physical leader.
- Before a model runs, the gripper is turned as it was in the model's training, when that is known: its
  camera turns with it. The app says when it turned it.
- **You go first.** It begins only when the arm does nothing else. After you press
  **Stop** it has to wait 20 seconds and to ask you.
- What it began before you switched it off does not go on when you switch it on again.
- The switch goes off when your tab closes or gives up control, at an E-STOP, when you start a round of
  tries, and when you connect, release or change the arm or its scene yourself. The same permission
  lasts across a scene change started by the app. The arm also stops when the app is closed or cancels.
- A model that an app runs is no try: **Run** does not ask you whether it worked.

A real arm is never moved by an app, whatever the switch says.

### Ask it about your data and models

*"Is pick-cube ready to train?"* *"Can I merge these two?"* *"Why did the training stop?"* *"Which model is
better?"*

It reads what the panel shows: datasets and the problems of their episodes, trainings with their loss, cost
and log, and how often each model worked. With fewer than 20 tries of a model it says that they are too few.
While a blind round goes on it is not told which model did what.

It starts no training. When one makes sense it leaves a **suggestion** with a reason, on **Home** and under
**Training**. **Review it** opens the usual form with its numbers: you see the price and approve it as
always. **Dismiss** removes it. When the dataset has changed since, the suggestion says so and cannot be used.

#### Review episode outcomes

Ask an app with **Look and act** and permission to see recorded pictures to look at your episodes
and suggest how each went. It can suggest completed, failed, cut short or unsure, with what it
saw. Find the suggestions on **Home**, under **Training**, and on the episodes themselves. Use
**Next** on the episode page to step through takes that need a look. The suggestions do not change
the dataset, delete takes or start training. The app can be wrong, so check some of the episodes
it calls completed too. You decide. **Dismiss** removes the suggestions and their episode marks.

### Have it make episodes in the simulation

*"Make 50 episodes of the red cube scene."* *"Make 30 more where the cube starts on the left."*

An app with **Look and act** can start [making episodes](#make-episodes-without-a-person) as a new dataset,
at most 100 at a time, in the whole start area of a scene or in a part of it. It never adds to a dataset that
is there. The job is under **Activity**, where you can cancel it, and waits while an arm is connected.

### Have it test models in simulation

*"Test my last two models on the cube scene."* *"Run a 20-place test on my desk scene."*

An app with **Look and act** can start an [automatic simulated test](#test-models-automatically-in-simulation)
for one or two downloaded models (`model_exam`), one test job at a time. It does not move the arm on
**Operate**, waits while an arm is connected, and cannot choose test seeds or start a final test outside
[an experiment](#let-it-run-an-experiment). The app follows progress with `job_read` and reads the finished round (without raw seeds) through
`model_results`. Simulated results say nothing about the real arm.

### Let it run an experiment

*"Teach the arm to put the red cube in the tray. It should work 16 times out of 20."*

An experiment goes from a goal to a model that reaches it, over hours or days, in simulation only. The
assistant in the panel suggests a plan as a card: the goal, the scene, how many places have to work, and
the most it may use. **Start the experiment** lets it begin. Within the plan it then makes episodes, joins
its own datasets and tests its models without asking again. Between two steps nobody is asked and nothing
is paid; when a step is over, the assistant wakes up, reads the result and begins the next one.

- **Good to know first** stands on the card of a plan or a training that may well fail: few episodes, with
  what earlier models did, or a start area that the gripper camera does not see all of. It stops nothing.
- **Each training waits for you.** Its card opens the form with the price, and you approve it there.
- **The most it may use:** 500 episodes, 3 trainings, $2 for the assistant's own answers and 7 days, or
  less if the plan says so. Trainings have a price of their own. At a limit it pauses.
- **The end:** one last test of the best model at 50 places that no model of the experiment was tested at.
  arm-lab counts the results; the assistant's words are its opinion. This test is made only once.
- **Pause**, **Go on** and **End it** are on the page of the experiment and in its chat. An **E-STOP**, or
  Stop in the chat, pauses it too. The Stop of the arm does so only while the assistant is at work. A job
  or a training that runs goes on: cancel it under **Activity** or **Training**.
- It also pauses after three steps in a row that did not work, and when the scene or the turn of the
  gripper is another one than in the plan.

See it under **Training → Experiments**: the steps with their results, the tests against the goal, where
the best model works, and what is left. On other pages a message says when it waits for you or is over.
Only one experiment goes on at a time. A connected AI app can suggest a plan too; once you start it, the
assistant in the panel carries it out. The app can do steps of it as well, but cannot ask for a training.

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
