<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="docs/img/logo-light.png">
    <img src="docs/img/logo-light.png" alt="arm-lab" width="280">
  </picture>
</h1>

<p align="center">
  <strong>Local agent and web panel for LeRobot SO-101 arms</strong><br>
  Browser setup, 60 Hz teleoperation, simulation, crash-safe LeRobot v3 recording, training, and running trained models — locally or over SSH.
</p>

<p align="center">
  <a href="https://github.com/mlihgenel/arm-lab/releases"><img src="https://img.shields.io/github/v/release/mlihgenel/arm-lab?include_prereleases&label=release" alt="GitHub Release"></a>
  <a href="https://github.com/mlihgenel/arm-lab/actions/workflows/ci.yml"><img src="https://github.com/mlihgenel/arm-lab/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/mlihgenel/arm-lab/actions/workflows/lerobot.yml"><img src="https://github.com/mlihgenel/arm-lab/actions/workflows/lerobot.yml/badge.svg" alt="LeRobot"></a>
  <img src="https://img.shields.io/badge/python-3.10--3.13-blue" alt="Python 3.10-3.13">
  <img src="https://img.shields.io/badge/lerobot-0.4.x%20%7C%200.7.x-orange" alt="LeRobot 0.4.x | 0.7.x">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-green" alt="License: Apache-2.0"></a>
</p>

https://github.com/user-attachments/assets/7e48fa9b-b878-4497-a829-fc14e4d8bd66

<p align="center">
  <sub>Real SO-101 follower (white) and leader (black) teleoperating at 60 Hz alongside the live arm-lab panel (wrist camera + synchronized 3D pose, LeRobot 0.7.1).</sub>
</p>

---

## Try it in 30 seconds (no hardware)

arm-lab ships with a mock SO-101 follower, leader, and camera — no arms and no LeRobot install needed:

```bash
pip install "arm-lab[sim] @ git+https://github.com/mlihgenel/arm-lab.git"
armlab open --demo
```

This starts a local mock agent and opens a paired browser tab where you can connect, teleoperate, inspect the 3D arm, record mock episodes, and test emergency stops. (If you plan to develop locally, clone the repository and install with `pip install -e ".[sim]"` instead.)

---

## Highlights

- **Single-flow browser setup (`armlab open`, `armlab setup --web`):** Identify USB serial ports by unplugging a cable, probe and preview cameras, and run interactive 3D calibration with live range tracking and motor write-back — switching seamlessly between setup and run mode in one process.
- **60 Hz teleoperation & live 3D view:** Real-time follower control with a 3D SO-101 model and a table of where the follower and the leader are, joint by joint, with the difference marked, smooth approach/park motions, and light and dark themes.
- **Simulation:** Drive a simulated SO-101 with your leader arm, build your own scenes, record there, replay episodes, or let `armlab sim generate` make them.
- **Train and try models:** Train ACT on Hugging Face Jobs (paid, the highest cost is approved first), run the model on the arm, and compare models with evaluation rounds.
- **Safety & security first:** Persistent `Space` emergency stop on every page and from every tab, single-operator control lock, one-time loopback pairing links (`armlab panel`), temperature/voltage/calibration guards, lost-link handling, and strict loopback-only binding.
- **Crash-safe LeRobot v3 recording:** User-paced episodes with multi-camera support, one file per episode with `fsync`, append to existing datasets, post-crash `armlab dataset validate` and `repair`, and non-destructive trash/restore.
- **Dataset delivery & background jobs (`armlab send`):** Upload datasets to the Hugging Face Hub or copy over SSH/rsync with pre-transfer diff preview and explicit approval, managed in an isolated job queue. HF tokens are never accepted over HTTP.
- **Diagnostics & repeatable benchmarking:** Live Diagnostics page (host CPU, processor temperature, WebSocket round-trip, tick latency/jitter), `armlab doctor --json`, and read-only `armlab benchmark` (`--attach`, `--compare`).

---

## Architecture

```mermaid
flowchart LR
    Browser["Browser Panel\n(React · 3D SO-101 · works offline)"]
    Tunnel["Loopback / SSH Tunnel\n(Paired tab · Single operator)"]
    Agent["arm-lab Agent\n(60 Hz control loop · Safety · Preview)"]
    HW["SO-101 Arms & Cameras\n(LeRobot 0.4.4+ / 0.7.x or Mock)"]
    Data["LeRobot v3 Datasets\n(Local · HF Hub · SSH)"]

    Browser <-->|"HTTP + WebSocket"| Tunnel
    Tunnel <--> Agent
    Agent <--> HW
    Agent --> Data
```

The agent listens on `127.0.0.1` only. For edge devices such as a Jetson Orin or Raspberry Pi, `armlab connect <host>` starts the agent over SSH, opens a local tunnel, and opens a paired panel tab on your laptop.

---

## Quick start

arm-lab is not published on PyPI yet. Install from a local clone with `.` in place of `arm-lab`:

### A. One computer with the arms plugged in

```bash
git clone https://github.com/mlihgenel/arm-lab.git
cd arm-lab
pip install ".[lerobot]"
armlab open
```

If no device is configured yet, `armlab open` launches the browser setup wizard (Ports → Cameras → Calibration → Save) and then opens the panel; press **Connect** on **Operate** to power the arms. You can also run `armlab doctor` at any time to verify ports, cameras, and calibration files.

If you already have a LeRobot environment (for example conda on a Jetson), install into it without the extra: `pip install -e .`. On a Jetson use the guarded installer, which never replaces PyTorch or NumPy: [docs/install.md](docs/install.md#jetson-and-other-edge-devices).

### B. An edge device (Jetson Orin, Raspberry Pi) reached over SSH

Install arm-lab on the edge device once, then from your laptop (no LeRobot required on the laptop):

```bash
pip install .
armlab connect my-device           # SSH host name or user@host
# a device that is not set up yet opens the setup by itself; to add a second one:
armlab connect my-device --setup
```

Details: [docs/remote.md](docs/remote.md).

### C. Built-in mock device (no hardware)

```bash
pip install ".[sim]"
armlab open --demo
```

---

## Supported hardware and systems

| | Support |
|---|---|
| **Arms** | SO-101 follower and SO-101 leader (Feetech servos over USB serial) |
| **Cameras** | Any OpenCV-readable camera (optional, single or multi-camera) |
| **OS** | Linux, macOS (Apple Silicon), Windows 10/11 (64-bit) — [OS notes](docs/install.md#notes-per-operating-system) |
| **Python** | 3.10–3.13 for real arms (LeRobot requirement); 3.10+ for mock and remote client |
| **LeRobot** | `0.7.x` on Python 3.12–3.13, `0.4.x` (`>=0.4.4`) on Python 3.10–3.11 (auto-selected by `[lerobot]`) |

Use Python **3.12** for new installs (`pip install ".[lerobot]"` installs LeRobot 0.7). Edge devices tied to Python 3.10 (such as JetPack 6 on Jetson Orin) automatically get the LeRobot 0.4 line. See [docs/install.md](docs/install.md#which-python).

---

## Safety

> [!WARNING]
> **The software stop is not a physical stop.** The emergency stop in the panel holds or releases the servos through the same computer, USB cable, and program that may have failed. Keep the follower arm's power supply within reach and be ready to pull the plug. Clear the area around the arm before the first move, and never leave a connected arm unattended.

---

## CLI overview

| Command | Purpose |
|---|---|
| `armlab open [--demo \| --local \| --remote]` | Main entry point: open the last device, choose a device, or try the demo |
| `armlab setup [--web]` | Create or update a device profile (terminal or browser wizard) |
| `armlab doctor [--json]` | Check Python, LeRobot, ports, cameras, calibration, and writable paths |
| `armlab serve` / `start \| stop \| restart \| status \| logs` | Run the agent in the foreground or manage it in the background |
| `armlab devices` | List the device profiles |
| `armlab connect HOST [--setup]` | Start the agent on a remote computer over SSH and open a tunneled panel |
| `armlab panel [--url]` | Open or print a one-time pairing link for the running agent |
| `armlab dataset list \| import \| revision \| validate \| compare \| merge \| repair \| delete \| restore \| empty-trash` | Inspect, import, verify, compare and merge, recover after a crash, or trash/restore datasets |
| `armlab sim generate --name NAME --episodes N` | Make simulated episodes without a person |
| `armlab send NAME --hub \| --to TARGET` | Preview diff and upload to Hugging Face Hub or copy over SSH/rsync |
| `armlab targets list \| check NAME` | The computers `send --to` can copy to |
| `armlab jobs list \| logs \| cancel` | Uploads, merges and other background work |
| `armlab train hardware \| plan \| start \| list \| models \| status \| logs \| cancel` | Train ACT on Hugging Face Jobs (paid) after approving the highest cost; go on from an earlier model with `--from` |
| `armlab benchmark [--attach] [--compare A B]` | Read-only control-loop timing report (isolated mock by default) |
| `armlab service install \| uninstall \| show` | Start the agent at boot (Linux, systemd) |

---

## Project status

arm-lab is in **active Alpha ([v0.1.0](https://github.com/mlihgenel/arm-lab/releases/tag/v0.1.0))**. Setup, 60 Hz teleoperation, crash-safe LeRobot v3 recording, opt-in streaming H.264 encoding (verified on Jetson Orin), Hub/SSH delivery, diagnostics, and read-only benchmarking are implemented and covered by 2,100+ automated tests. The new panel, simulation, Hub dataset versioning, training on Hugging Face Jobs and running models are on `main` and not released yet; Colab is planned next.

---

## Documentation

- [Install](docs/install.md) — requirements, Python/LeRobot lines, OS notes, Jetson safe install, calibration
- [Usage](docs/usage.md) — panel tour, simulation, recording, training, running models, benchmarking, stopping cleanly
- [Configuration](docs/configuration.md) — device files, safety thresholds, environment variables
- [Remote devices](docs/remote.md) — SSH, tunnels, background agent, systemd service
- [Architecture](docs/architecture.md) & [Protocol](docs/protocol.md) — state machine, HTTP/WebSocket API, metrics
- [Development](docs/development.md) & [CONTRIBUTING.md](CONTRIBUTING.md) — running tests, lint, contributing
- [CHANGELOG.md](CHANGELOG.md) — release history and unreleased changes

---

## Contributing & feedback

Contributions, bug reports, and real-hardware test reports are very welcome — especially on **Windows**, **macOS with LeRobot 0.7**, **Raspberry Pi**, and for adding support for additional LeRobot arms (such as SO-100 or Koch).

- Read [CONTRIBUTING.md](CONTRIBUTING.md) and [docs/development.md](docs/development.md) to get started (no physical arm needed — everything runs against the mock device).
- Browse [`good first issue`](https://github.com/mlihgenel/arm-lab/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22) or [`help wanted`](https://github.com/mlihgenel/arm-lab/issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22), or join [GitHub Discussions](https://github.com/mlihgenel/arm-lab/discussions).
- Participation is governed by our [Code of Conduct](CODE_OF_CONDUCT.md). For private security reports, see [SECURITY.md](SECURITY.md).

---

## License

arm-lab is licensed under the [Apache License, Version 2.0](LICENSE). Bundled third-party assets (React, Three.js, Alpine.js, fonts, SO-101 3D meshes) retain their respective licenses; see [NOTICE](NOTICE).
