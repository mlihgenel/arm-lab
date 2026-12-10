# arm-lab

arm-lab is a small agent and web panel for LeRobot SO-101 arms. You plug a follower and a
leader arm (and a camera) into a computer, start one process, and use a browser to connect,
teleoperate, record LeRobot v3 datasets and watch the arm's health. The agent runs on Linux,
macOS and Windows, on your laptop or on an edge device (Jetson, Raspberry Pi) that you reach
over SSH.

<!-- screenshot: docs/img/panel.png -->

## Features

- Teleoperation: the follower copies the leader at 60 Hz (configurable).
- Dataset recording in the LeRobot v3 format, paced by you: start each episode, re-record, stop.
- Live camera preview with a selectable rate and size, to save CPU and bandwidth on edge devices.
- Health display: voltage, temperature and calibration check of both arms.
- Safety stops: emergency stop (Space key), temperature and voltage limits, lost-link detection.
- Rest pose: save a pose, return to it, or park the arm and disconnect.
- Edge device support: the agent listens on loopback only; `armlab connect` starts it over SSH
  and opens a tunnel.
- Built-in mock device: try the whole panel with no hardware and no LeRobot.

## Supported hardware and systems

| | |
|---|---|
| Arms | SO-101 follower and SO-101 leader (Feetech servos, USB serial) |
| Camera | any OpenCV-readable camera (optional) |
| OS | Linux, macOS (Apple Silicon) and Windows 10/11 (64-bit); [notes per system](docs/install.md#notes-per-operating-system) |
| Python | 3.10 or newer; 3.12 recommended. Real arms need 3.13 or older (LeRobot) |
| LeRobot | needed for real arms only: 0.7.x on Python 3.12+, 0.4.x (0.4.4+) on Python 3.10–3.11 |

**Which Python?** Use 3.12 for a new install: `pip install "arm-lab[lerobot]"` then brings
LeRobot 0.7. Devices tied to an older Python, such as a Jetson with JetPack 6 (Python 3.10),
get the LeRobot 0.4 line automatically. [Details](docs/install.md#which-python).

## Safety

**The software stop is not a physical stop.** The emergency stop in the panel holds or releases
the servos through the same computer, USB cable and program that may have failed. Keep the
follower arm's power supply within reach and be ready to pull the plug. Clear the area around the
arm before the first move, and never leave a connected arm unattended.

## Quick start

arm-lab is not on PyPI yet. Until it is, run the `pip install` lines below from a clone of
this repository with `.` in place of `arm-lab` (for example `pip install ".[lerobot]"`).

### A. One computer with the arms plugged in

```bash
pip install "arm-lab[lerobot]"
armlab setup      # finds the arms and camera, writes a device file
armlab doctor     # checks the installation and the device file
armlab serve      # opens the panel at http://localhost:8000
```

The arms need a LeRobot calibration first (`lerobot-calibrate`); see [docs/install.md](docs/install.md).
If you already have a LeRobot environment, install arm-lab into it instead: `pip install -e .`.

### B. An edge device (Jetson, Raspberry Pi) reached over SSH

Install and run `armlab setup` on the device once. Then, from your laptop:

```bash
pip install arm-lab                 # no LeRobot needed on the laptop
armlab connect my-device           # an SSH host name or user@host
```

This starts the agent on the device, opens an SSH tunnel and opens the panel. Details:
[docs/remote.md](docs/remote.md).

### C. No hardware (the mock device)

```bash
pip install arm-lab
armlab serve --device mock
```

## Documentation

- [Install](docs/install.md): requirements, which Python, notes for Linux, macOS, Windows and
  Jetson, calibration
- [Usage](docs/usage.md): a tour of the panel and the recording workflow
- [Configuration](docs/configuration.md): files, device and safety settings, environment variables
- [Remote devices](docs/remote.md): SSH, tunnel, background agent, service
- [Development](docs/development.md) and [CONTRIBUTING.md](CONTRIBUTING.md)
- [Architecture](docs/architecture.md) and [protocol](docs/protocol.md)
- [Changelog](CHANGELOG.md)

## License

arm-lab is licensed under the [Apache License, Version 2.0](LICENSE). The bundled Alpine.js is
under the MIT License; see [NOTICE](NOTICE).
