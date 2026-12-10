# Install

## Requirements

- Linux or macOS (Windows is untested).
- Python 3.10 or newer. Use 3.12 for a new install; see [Which Python?](#which-python) below.
- For real arms: an SO-101 follower and leader, each with its own power supply and USB cable
  (the follower is normally 12 V, the leader 5 V). A USB camera is optional.
- For real arms: LeRobot with the Feetech extra. `pip install "arm-lab[lerobot]"` picks the
  right release for your Python. arm-lab does not need LeRobot for the mock device or on a
  laptop that only connects to an edge device.

## Which Python?

arm-lab supports two LeRobot release lines, because LeRobot 0.5 and newer need Python 3.12
while some edge devices are tied to an older Python:

| Your Python | LeRobot installed by `arm-lab[lerobot]` | Typical use |
|---|---|---|
| 3.12 or 3.13 | 0.7.x | new installs on a laptop, desktop or Raspberry Pi OS Trixie |
| 3.10 or 3.11 | 0.4.x (0.4.4 or newer) | Jetson with JetPack 6 (Python 3.10), Raspberry Pi OS Bookworm (3.11) |
| 3.14 or newer | none: LeRobot does not run there yet | the mock device and `armlab connect` only |

If LeRobot is already installed, arm-lab uses that release when it is one of the two lines
(an existing 0.4 environment on Python 3.12 is fine). `armlab doctor` shows which line you have
and what to change when the combination does not work.

## Install with pip or uv

One command, with LeRobot included:

```bash
pip install "arm-lab[lerobot]"
# or, in a fresh environment with uv
uv venv --python 3.12 && uv pip install "arm-lab[lerobot]"
```

Without the extra, arm-lab installs only its own small dependencies (FastAPI, uvicorn, pydantic,
PyYAML, numpy, pyserial). That is enough for the mock device and for `armlab connect`.

| Extra | Adds |
|---|---|
| `lerobot` | `lerobot[feetech]` for real arms and dataset recording |
| `dev` | pytest, ruff, httpx, OpenCV (see [development.md](development.md)) |

To install from a source checkout instead:

```bash
git clone <repository-url> arm-lab && cd arm-lab
pip install -e ".[lerobot]"
```

## Into an existing LeRobot environment

If you already have an environment where LeRobot works (a conda environment, a venv), activate it
and install arm-lab there, without the extra:

```bash
conda activate lerobot        # or: source ~/venvs/lerobot/bin/activate
git clone <repository-url> arm-lab && cd arm-lab
pip install -e .
```

Check that pip did not change PyTorch or NumPy: `pip list | grep -iE "torch|numpy"`. On a device
with a hand-built PyTorch, use the guarded installer below.

## Jetson and other edge devices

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

- LeRobot and PyTorch are loaded only when you press Connect, so the agent idles at low memory.
- Use `armlab connect` from your laptop instead of a monitor on the device ([remote.md](remote.md)).
- Pick a lower preview rate to save CPU ([usage.md](usage.md)).

## Serial port permissions (Linux)

Your user must be allowed to open the USB serial ports:

```bash
sudo usermod -aG dialout $USER     # then log out and back in
ls -l /dev/serial/by-id/           # stable names for the two arms
```

Use the `/dev/serial/by-id/...` paths in the device file. `/dev/ttyACM0` and `/dev/ttyUSB0`
change when cables are replugged (the two arms can swap), so arm-lab refuses them. On macOS the
ports look like `/dev/tty.usbmodem...`. `armlab setup` lists them for you.

## Calibration

arm-lab never calibrates an arm. Calibrate once with LeRobot, for example:

```bash
lerobot-calibrate --robot.type=so101_follower --robot.port=<follower-port> --robot.id=follower_arm
lerobot-calibrate --teleop.type=so101_leader --teleop.port=<leader-port> --teleop.id=leader_arm
```

Check the exact options with `lerobot-calibrate --help` for your LeRobot version. The calibration
files are stored in LeRobot's calibration folder (by default
`~/.cache/huggingface/lerobot/calibration`) and are named by the `id`. Put the same ids and the
folder in the device file (`armlab setup` asks for them).

When you connect, arm-lab compares the calibration file with the values in the motors. If they
differ, the panel shows the differences and does not move anything. It can write the file's
calibration to the motors, but only after you confirm in the panel.

## Verify with `armlab doctor`

```bash
armlab setup      # writes ~/.config/armlab/devices/<name>.yaml
armlab doctor     # read-only checks, with a fix for each problem
```

`doctor` checks the Python and package versions, whether LeRobot is installed, the server port,
the serial ports (present and readable), the calibration files and the camera. It does not open
a port or move an arm, so it is safe while an agent is running. Use `armlab doctor --device
mock` to check an install without hardware.

## Uninstall

```bash
armlab stop                      # if a background agent runs
armlab service uninstall         # if you installed the systemd service
pip uninstall arm-lab
```

Your files stay where they are: settings in `~/.config/armlab`, datasets in
`~/.local/share/armlab/datasets`, logs in `~/.local/state/armlab` (Windows: settings in
`%APPDATA%\armlab`, datasets and logs in `%LOCALAPPDATA%\armlab`). Delete them by hand if you
want them gone ([configuration.md](configuration.md#files-and-folders)).
