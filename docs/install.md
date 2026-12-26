# Install

## Requirements

- Linux, macOS or Windows (64-bit). See [Notes per operating system](#notes-per-operating-system).
- Git, and Make (macOS: `xcode-select --install` brings both; Ubuntu, Debian: `sudo apt install git make`).
  Windows needs only Git.
- [uv](https://docs.astral.sh/uv/) **or** Python 3.10 to 3.13. uv also brings a Python; see
  [Which Python?](#which-python) below.
- For real arms: an SO-101 follower and leader, each with its own power supply and USB cable
  (the follower is normally 12 V, the leader 5 V). A USB camera is optional.
- For real arms: LeRobot. The `lerobot` extra of arm-lab installs the right release for your Python.
  The demo, and a laptop that only connects to another computer, do not need it.

## Pick a route

| You have | Go to |
|---|---|
| A Mac or a Linux computer | [In a folder of its own](#in-a-folder-of-its-own) |
| Windows | [Windows](#windows) |
| An environment where LeRobot already works | [Into an existing LeRobot environment](#into-an-existing-lerobot-environment) |
| A Jetson or another edge device with its own PyTorch | [Jetson and other edge devices](#jetson-and-other-edge-devices) |
| arm-lab 0.2 from the old `curl` command | [From the old installer](#from-the-old-installer) |

## In a folder of its own

```bash
git clone https://github.com/mlihgenel/arm-lab.git
cd arm-lab
make start      # the panel, with a simulated arm
make arms       # only for real arms: adds LeRobot and PyTorch
```

`make start` makes a Python environment in the folder (`.venv`), installs the panel and the simulation there and
opens the panel. Nothing goes into your other Python environments, nothing needs `sudo`, and no PyTorch comes
with it. Type `make start` again whenever you want to open the panel.

`make arms` adds LeRobot and PyTorch to the same `.venv`. On Linux without an NVIDIA card it takes the PyTorch for
the processor, which saves about 2.5 GB.

For every other command, activate the environment once in each new terminal:

```bash
source .venv/bin/activate
armlab doctor                 # or stop, connect, dataset, ...
```

If you would rather not do that, run `make link` once: it puts a link to `armlab` into `~/.local/bin`, and the
command works in every folder. It never replaces another `armlab` there.

| Command | What it does |
|---|---|
| `make start` | set up what is missing, and open the panel. `PORT=8001` chooses another port |
| `make arms` | add LeRobot and PyTorch, for real arms |
| `make here` | [use the active environment](#into-an-existing-lerobot-environment) instead of `.venv` |
| `make update` | get the newest arm-lab, and what it needs |
| `make link` | make `armlab` work in every folder |
| `make clean` | remove `.venv` and the link |

`arms`, `update` and `clean` stop when arm-lab runs: disconnect the arm and run `armlab stop` first. Without Make,
`sh scripts/setup.sh start` does the same as `make start`, and so on.

The first start takes a little longer, because macOS checks each new library once. uv and pip keep what they
download in their own cache folders (`~/.cache/uv`, `~/.cache/pip` or `~/Library/Caches/pip`), and uv its Python in
`~/.local/share/uv`; that is all that is written outside the folder, apart from
[your settings and datasets](configuration.md#files-and-folders).

### From the old installer

arm-lab 0.2 came with a `curl` command, into a place of uv's own. Clone as above, and remove the old one so that
`armlab` means the new one:

```bash
armlab stop
uv tool uninstall arm-lab
```

If there is no `uv` command, the old line removes it too, with `| sh -s -- --uninstall` at its end. Your settings,
datasets and models stay, and the new one finds them.

## Which Python?

arm-lab supports two LeRobot release lines, because LeRobot 0.5 and newer need Python 3.12
while some edge devices are tied to an older Python:

| Your Python | LeRobot installed by the `lerobot` extra | Typical use |
|---|---|---|
| 3.12 or 3.13 | 0.7.x | new installs on a laptop, desktop or Raspberry Pi OS Trixie |
| 3.10 or 3.11 | 0.4.x (0.4.4 or newer) | Jetson with JetPack 6 (Python 3.10), Raspberry Pi OS Bookworm (3.11) |
| 3.14 or newer | none: LeRobot does not run there yet | the mock device and `armlab connect` only |

If LeRobot is already installed, arm-lab uses that release when it is one of the two lines
(an existing 0.4 environment on Python 3.12 is fine). `armlab doctor` shows which line you have
and what to change when the combination does not work.

## With pip

arm-lab is not on PyPI, so `pip install arm-lab` does not work: the commands name this repository, and need
git. Make an environment of its own first. Many systems refuse `pip install` outside of one.

```bash
python3.12 -m venv arm-lab-env         # python3.13, 3.11 or 3.10 work too
source arm-lab-env/bin/activate        # do this again in every new terminal
pip install "arm-lab[lerobot,sim] @ git+https://github.com/mlihgenel/arm-lab.git"
```

Windows has [its own commands](#windows). With uv, `uv venv --python 3.12 arm-lab-env` also gets Python 3.12 if
you do not have it, and `uv pip install` takes the place of `pip install`.

What stands in the brackets decides what else is installed:

| Extra | Adds |
|---|---|
| `lerobot` | LeRobot with the driver of the arms, and PyTorch: for real arms and for recording datasets |
| `sim` | MuJoCo and OpenCV: for the simulated arm ([usage.md](usage.md#simulation)) |
| `dev` | pytest, ruff, httpx, OpenCV (see [development.md](development.md)) |

Without any extra (`pip install "arm-lab @ git+https://github.com/mlihgenel/arm-lab.git"`), arm-lab is small.
That is enough for `armlab connect` and for the demo; its camera picture needs OpenCV, which `sim` and
`lerobot` bring.

To update later, install arm-lab again by force, and then anything new that it needs. A plain
`pip install --upgrade` can leave the old code in place. In the second line, name the extras that you installed
before: `[lerobot,sim]`, `[sim]` or none. If an agent runs, finish with `armlab restart`.

```bash
pip install --force-reinstall --no-deps "arm-lab @ git+https://github.com/mlihgenel/arm-lab.git"
pip install "arm-lab[lerobot,sim] @ git+https://github.com/mlihgenel/arm-lab.git"
```

## Into an existing LeRobot environment

If you already have an environment where LeRobot works (a conda environment, a venv), activate it
and add arm-lab there:

```bash
conda activate lerobot        # or: source ~/venvs/lerobot/bin/activate
git clone https://github.com/mlihgenel/arm-lab.git
cd arm-lab
make here
armlab open
```

It adds only what is missing and changes no version in the environment. If that is not possible, it says so and
changes nothing. It needs LeRobot 0.7, or 0.4.4 and newer 0.4. Update with `git pull` and `make here`. On a device
with a hand-built PyTorch, use the guarded installer below.

## Jetson and other edge devices

Which LeRobot line a device gets depends on its Python ([Which Python?](#which-python)):

| Device | System Python | LeRobot line |
|---|---|---|
| Jetson Orin with JetPack 6 | 3.10 | 0.4 |
| Jetson with JetPack 7 (Ubuntu 24.04) | 3.12 | 0.7 |
| Raspberry Pi OS Bookworm | 3.11 | 0.4 |
| Raspberry Pi OS Trixie | 3.13 | 0.7 |

On a Jetson (for example an Orin) PyTorch is usually built for the board. A normal
`pip install` can replace it with a wheel that does not work. `scripts/safe-install.sh` (a bash
script for Linux edge devices; a laptop does not need it) installs arm-lab and stops before
changing anything important:

1. It runs `pip install --dry-run` and reads what pip would install or remove.
2. If that includes a protected package, it exits and installs nothing.
3. Otherwise it installs with a constraints file, then runs `pip check` and reports new conflicts.

Run it from the repository root inside the activated environment:

```bash
bash scripts/safe-install.sh -c examples/constraints/jetson-orin.txt
```

Protected packages default to numpy, torch, torchvision, pydantic and opencv. Change the list
with the `PROTECT` environment variable. Copy `examples/constraints/jetson-orin.txt` and edit it
to pin the versions that are already installed on your device (`pip freeze | grep -iE "numpy|torch"`).

Notes for edge devices:

- A running agent for a real device loads LeRobot and PyTorch in the background when it starts
  (a few seconds, a few hundred MB). Connect waits for it if you press it earlier.
- Use `armlab connect` from your laptop instead of a monitor on the device ([remote.md](remote.md)).
- Pick a lower preview rate to save CPU ([usage.md](usage.md)).

## Notes per operating system

`armlab setup` finds the arms on every system: it lists the USB serial ports, asks you to unplug
one arm and sees which port disappears. It also records each USB adapter's serial number
(`usb_serial`), so if the two arms' cables are ever swapped, connecting refuses instead of
driving the wrong arm.

### Linux

Your user must be allowed to open the USB serial ports:

```bash
sudo usermod -aG dialout $USER     # then log out and back in
ls -l /dev/serial/by-id/           # stable names for the two arms
```

The device file uses the `/dev/serial/by-id/...` paths. `/dev/ttyACM0` and `/dev/ttyUSB0` change
when cables are replugged (the two arms can swap), so arm-lab accepts them only together with
`usb_serial` (for example in a container without the by-id links).

Cameras are listed under `/dev/v4l/by-id/` (or `/dev/v4l/by-path/`). On Python 3.12+, LeRobot
0.7 installs a CUDA 13 build of PyTorch on Linux; using the GPU needs NVIDIA driver 580 or newer,
while the arms and recording run on the CPU either way.

### macOS

- Apple Silicon. LeRobot 0.7 (Python 3.12+) needs macOS 14 or newer.
- The arms appear as `/dev/tty.usbmodem...` (or `/dev/tty.usbserial...` /
  `/dev/tty.wchusbserial...`). Recent macOS versions drive the SO-101 adapters without an extra
  driver. Bluetooth ports are ignored.
- Cameras are opened by index: `0` is the first camera. The first time, macOS asks whether your
  terminal app may use the camera; until you allow it (System Settings, Privacy & Security,
  Camera), the preview stays empty. If a USB camera or hub is unplugged while the agent is open,
  restart the agent (`Ctrl-C` and start again) so macOS AVFoundation refreshes the camera session.

### Windows

Windows 10 or 11, 64-bit. In PowerShell:

```powershell
winget install --id Git.Git            # if you do not have it
winget install --id astral-sh.uv       # or Python 3.12; then open a new PowerShell
git clone https://github.com/mlihgenel/arm-lab.git
cd arm-lab
.\start.cmd                            # the panel, with a simulated arm
.\start.cmd arms                       # only for real arms: adds LeRobot and PyTorch
```

`.\start.cmd` again opens the panel, `.\start.cmd update` gets the newest arm-lab, and `.\start.cmd clean` removes
`.venv`. For every other command, such as `armlab stop`, activate the environment once in each new terminal:

```powershell
.venv\Scripts\activate       # refused? run first: Set-ExecutionPolicy -Scope Process RemoteSigned
```

- The arms appear as COM ports (`COM3`, `COM4`, ...). Windows normally installs a driver for the
  SO-101 adapters by itself. If an adapter shows up in Device Manager with a warning sign, install
  the driver from the chip maker (WCH, CH343/CH340).
- Keep `usb_serial` in the device file (`armlab setup` writes it): a COM number can change when an
  adapter moves to another USB socket, and the serial number still identifies the arm.
- Cameras are opened by index, as on macOS.
- `armlab start` and `armlab stop` run the agent in the background, and `stop` parks the arm
  first, as on Linux. There is no `armlab service` (it uses systemd).
- Settings live in `%APPDATA%\armlab`, datasets and logs in `%LOCALAPPDATA%\armlab`.
- Recording encodes video with PyAV, which brings its own FFmpeg. LeRobot reads videos faster with
  torchcodec, which needs FFmpeg's shared libraries on Windows; without them LeRobot falls back to
  PyAV.
- Windows can be the laptop in [remote.md](remote.md) (it has an SSH client), but `armlab connect`
  cannot start an agent on a Windows computer: the device side needs Linux or macOS.

## First start

```bash
armlab open
```

Your browser shows **Home**, with a simulated arm. Every page works with it, so nothing has to be set up
before you look around.

When you want to use your arms, choose **Set up your arms** on Home (also in **Settings → Arms**, and when
you choose **Real arm** on Operate). Go through Ports, Cameras, Calibration and Save. You can leave at any
time, and calibrate an arm later: it cannot be connected before that. Afterwards open **Operate** and press
**Connect** to power the arms.
[remote.md](remote.md) covers remote devices and changing the device.

On a computer without a browser, `armlab setup` asks the same questions in the terminal.

## Calibration

The setup calibrates an arm step by step (**Calibration**). If you already have LeRobot
calibration files, setup finds them and you can skip this. You can also calibrate with LeRobot
itself, for example:

```bash
lerobot-calibrate --robot.type=so101_follower --robot.port=<follower-port> --robot.id=follower_arm
lerobot-calibrate --teleop.type=so101_leader --teleop.port=<leader-port> --teleop.id=leader_arm
```

Check the exact options with `lerobot-calibrate --help` for your LeRobot version. The calibration
files are stored in LeRobot's calibration folder (by default
`~/.cache/huggingface/lerobot/calibration`) and are named by the `id`. Put the same ids and the
folder in the device file (`armlab setup` asks for them).

When you connect, arm-lab compares the calibration file with the values in the motors. If they
differ, the panel shows the differences (**Diagnostics → Arms**) and does not move anything. It can write
the file's calibration to the motors, but only after you confirm in the panel.

When both arms have calibration files, setup and `armlab doctor` also compare their joint
ranges and warn if one arm covers noticeably less of a joint than the other (20° or more on a
body joint, 35% or more on the gripper). It is advisory only and never blocks Connect or saving.

## Verify with `armlab doctor`

```bash
armlab open       # the first time: writes ~/.config/armlab/devices/<name>.yaml
armlab doctor     # read-only checks, with a fix for each problem
```

`doctor` checks the Python and package versions, that the config, data and state folders can be
written, whether LeRobot is installed, the server port, the serial ports (present and readable),
the calibration files and the camera. It does not open a port or move an arm, so it is safe while
an agent is running. Use `armlab doctor --device mock` to check an install without hardware.

Every problem comes with the reason and one next step. `doctor` never upgrades a package or runs
a command as administrator for you. For scripts and the panel, `armlab doctor --json` prints the
same checks as data: `ok`, the counts, and a list of `{id, status, name, detail, fix}` with
stable ids such as `follower_port`. The exit code is 1 when a check fails.

In the panel, open **Diagnostics → Computer** and press **Run checks** under **Installation checks**. The report comes
from the agent’s computer, including the port it actually uses. The panel caches the result for
30 seconds and masks local paths and credentials. Use the terminal command for exact local paths.

`armlab dataset` and `armlab send` return 0 for success, 1 when `validate` or `repair` found a
problem, `compare` found datasets that cannot be merged or a question was answered no, and 2 for a
refused request such as a dataset that a job or another command is working on. Other commands have
their own codes (for example 130 after Ctrl-C).

## Uninstall

```bash
armlab stop                      # if a background agent runs
armlab service uninstall         # if you installed the systemd service
make clean                       # and then delete the folder
```

If you installed it with pip, use `pip uninstall arm-lab` instead of the last line.

Your files stay where they are: settings in `~/.config/armlab`, datasets in
`~/.local/share/armlab/datasets`, logs in `~/.local/state/armlab` (Windows: settings in
`%APPDATA%\armlab`, datasets and logs in `%LOCALAPPDATA%\armlab`). Delete them by hand if you
want them gone ([configuration.md](configuration.md#files-and-folders)).
