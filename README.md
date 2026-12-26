<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-dark.svg">
    <img src="docs/img/logo-light.svg" alt="arm-lab" width="170">
  </picture>
</h1>

<p align="center">
  Drive, record, train and run a LeRobot SO-101 arm from your browser.
</p>

<p align="center">
  <a href="https://github.com/mlihgenel/arm-lab/releases"><img src="https://img.shields.io/github/v/release/mlihgenel/arm-lab?include_prereleases&label=release" alt="GitHub Release"></a>
  <a href="https://github.com/mlihgenel/arm-lab/actions/workflows/ci.yml"><img src="https://github.com/mlihgenel/arm-lab/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.10--3.13-blue" alt="Python 3.10-3.13">
  <img src="https://img.shields.io/badge/lerobot-0.4%20%7C%200.7-orange" alt="LeRobot 0.4 | 0.7">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-green" alt="License: Apache-2.0"></a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/operate-dark.webp">
    <img src="docs/img/operate-light.webp" alt="The Operate page: a large 3D view of the arm, camera pictures, joint values and the emergency stop">
  </picture>
</p>

arm-lab is a small program for the computer that your [SO-101](https://github.com/TheRobotStudio/SO-ARM100)
arms are plugged into. It opens a panel in your browser, on the same computer or on your laptop over SSH.
There you can:

- set up the arms: find the USB ports and cameras, and calibrate;
- drive the follower arm with the leader arm, with an emergency stop on every page;
- record datasets in the [LeRobot](https://github.com/huggingface/lerobot) format, and watch, clean up and merge them;
- train a model on a rented Hugging Face GPU, run it on the arm, and count how often it works;
- do most of this with a simulated arm too.

The project is young (alpha): commands and files may still change between versions.

## Install

```bash
git clone https://github.com/mlihgenel/arm-lab.git
cd arm-lab
make start
```

This sets up the panel in the folder and opens it with a simulated arm: connect it and move its joints with
sliders, without any hardware. Everything goes into `.venv` in that folder. There is no `sudo`, your other Python
environments stay as they are, and deleting the folder removes arm-lab.

You need Git, Make, and either [uv](https://docs.astral.sh/uv/) or Python 3.10 to 3.13. The first start downloads
about 80 MB.

**With real arms**, add LeRobot and PyTorch to the same folder, and open the panel again. In all that is a download of
about 400 MB on a Mac, 900 MB on Linux, and 3.3 GB on Linux with an NVIDIA card:

```bash
make arms
make start
```

Choose **Set up your arms** on the first page. The panel finds the ports and cameras and calibrates both arms, now
or later. Afterwards, open **Operate** and press **Connect**: the motors switch on and hold the arm where it is.

For all other commands, activate the environment once in each new terminal, or run `make link` once and never again:

```bash
source .venv/bin/activate
armlab doctor         # checks the installation and says how to fix what it finds
armlab stop           # stops the program that runs in the background
```

- **To update**, run `make update`.
- **You already have LeRobot 0.7?** Activate its environment and run `make here` instead: it adds only what is missing.
- **Windows:** `.\start.cmd` instead of `make start`, see [docs/install.md](docs/install.md#windows).
- **Jetson, or you prefer pip:** follow [docs/install.md](docs/install.md).
- **You installed arm-lab with the old `curl` command?** [Remove that one first](docs/install.md#from-the-old-installer).
- **The arms are on another computer**, such as a Raspberry Pi: install arm-lab on both, then run
  `armlab connect HOST` on your laptop ([docs/remote.md](docs/remote.md)).

## The pages

<table>
  <tr>
    <td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/img/record-dark.webp"><img src="docs/img/record-light.webp" alt="The Record page"></picture><br><b>Record</b>: episode by episode, at your pace. Every saved episode is safe on disk.</td>
    <td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/img/episodes-dark.webp"><img src="docs/img/episodes-light.webp" alt="The episode viewer"></picture><br><b>Datasets</b>: watch an episode with its cameras, the arm and every joint on one timeline.</td>
  </tr>
  <tr>
    <td><picture><source media="(prefers-color-scheme: dark)" srcset="docs/img/home-dark.webp"><img src="docs/img/home-light.webp" alt="The Home page"></picture><br><b>Home</b>: what is connected, and what to do next.</td>
    <td><picture><source media="(prefers-color-scheme: dark)" srcset="docs/img/scenes-dark.webp"><img src="docs/img/scenes-light.webp" alt="The Scenes page"></picture><br><b>Scenes</b>: put together the table that the simulated arm works on.</td>
  </tr>
</table>

There are also **Operate** (above), **Training**, **Run** (let a trained model drive the arm, and compare
models), **Activity**, **Diagnostics** and **Settings**. [docs/usage.md](docs/usage.md) describes them all. Much of it works in the terminal too:
`armlab --help`.

Training on Hugging Face costs money. The panel shows the most it can cost and starts nothing before you
agree.

## What it works with

| | |
|---|---|
| Arms | SO-101 follower and leader |
| Cameras | USB cameras that OpenCV can open; one, several or none |
| Computer | Linux, macOS (Apple Silicon) or Windows 10/11, 64-bit |
| LeRobot | 0.7 on Python 3.12 and 3.13, 0.4 on Python 3.10 and 3.11; the installation chooses the right one |
| Models | ACT |

arm-lab has been used with real arms on macOS and on a Jetson Orin. On Windows only the automated tests have
run so far. Reports from [other computers](https://github.com/mlihgenel/arm-lab/issues/new/choose) are very welcome.

## Safety

> [!WARNING]
> **The emergency stop in the panel is software.** It needs the computer, the USB cable and this program to
> work. Keep the power plug of the follower within reach, keep the space around the arm free, and never leave
> a connected arm alone.

The panel can only be reached from the computer it runs on, or through your own SSH connection, and only with
a one-time link. To report a security problem, see [SECURITY.md](SECURITY.md).

## Documentation

- [Install](docs/install.md): every system, existing LeRobot environments, Jetson, calibration
- [Usage](docs/usage.md): every page, recording, simulation, training, running models
- [Remote devices](docs/remote.md): SSH, starting at boot
- [Configuration](docs/configuration.md): device files, safety limits, scenes
- [Architecture](docs/architecture.md) and [protocol](docs/protocol.md): how it works inside
- [Contributing](CONTRIBUTING.md), [development](docs/development.md) and the [changelog](CHANGELOG.md)

Questions and ideas are welcome in [Discussions](https://github.com/mlihgenel/arm-lab/discussions). You do not
need an arm to contribute: the tests run without one.

## License

[Apache-2.0](LICENSE). Parts made by others, such as the 3D model of the arm, keep their own licenses: see
[NOTICE](NOTICE).
