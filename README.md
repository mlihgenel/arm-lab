<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/logo-dark.svg">
    <img src="docs/img/logo-light.svg" alt="arm-lab" width="290">
  </picture>
</h1>

<p align="center">
  <b>Teach a robot arm from your browser.</b><br>
  Drive, record, train and run a LeRobot SO-101 arm. No arm yet? Start with the simulated one.
</p>

<p align="center">
  <a href="https://github.com/mlihgenel/arm-lab/releases"><img src="https://img.shields.io/github/v/release/mlihgenel/arm-lab?include_prereleases&label=release" alt="GitHub Release"></a>
  <a href="https://github.com/mlihgenel/arm-lab/actions/workflows/ci.yml"><img src="https://github.com/mlihgenel/arm-lab/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.12%20%7C%203.13-blue" alt="Python 3.12 | 3.13">
  <img src="https://img.shields.io/badge/lerobot-0.7-orange" alt="LeRobot 0.7">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-green" alt="License: Apache-2.0"></a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/hero-still.webp">
    <img src="docs/media/hero.webp" alt="Left: a person moves the leader arm by hand and the follower arm does the same. Right: the arm-lab panel shows the same motion in 3D, with the camera picture and the joint values" width="100%">
  </picture>
</p>

<p align="center"><sub>Real arms. The panel replays the motion recorded in that session.</sub></p>

arm-lab is a small program for the computer that your [SO-101](https://github.com/TheRobotStudio/SO-ARM100)
arms are plugged into. It opens a panel in your browser, on the same computer or on your laptop over SSH.
You show the arm a task, it records what you do as a [LeRobot](https://github.com/huggingface/lerobot) dataset,
a model learns from it, and the model drives the arm. With the simulated arm you can also
just [ask an assistant](#or-just-ask) for it.

The project is young (alpha): commands and files may still change between versions.

## Try it now

```bash
git clone https://github.com/mlihgenel/arm-lab.git
cd arm-lab
make start
```

No arm needed: this opens the panel with a simulated arm. Open **Operate**, press **Connect** and move its joints
with the sliders. Everything goes into `.venv` in that folder. There is no `sudo`, your other Python
environments stay as they are, and deleting the folder removes arm-lab.

You need Git, Make, and either [uv](https://docs.astral.sh/uv/) or Python 3.12 or 3.13. The first start downloads
about 80 MB.

## From the first move to a trained model

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/tour-still.webp">
    <img src="docs/media/tour.webp" alt="The panel in use: the simulated arm puts a cube in a bin, two episodes are recorded, one is watched again with its cameras and joint curves, and a training runs to its end" width="100%">
  </picture>
</p>

<p align="center"><sub>Simulated arm, sped up. The training at the end is a real one of 1 h 32 min, played back.</sub></p>

1. **Operate:** move the leader arm by hand, and the follower does the same.
2. **Record:** show the task again and again, episode by episode, at your pace. Every saved episode is safe on disk.
3. **Datasets:** watch each episode with its cameras, the arm and every joint on one timeline. Delete the bad
   ones, and merge datasets.
4. **Training:** train a model on a rented Hugging Face GPU and watch how it goes. **This costs money.** The panel
   shows the most it can cost and starts nothing before you agree.
5. **Run:** let the model drive the arm, and count how often it works. Compare up to four models fairly.

## Drive it

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/drive-still.webp">
    <img src="docs/media/drive.webp" alt="The Operate page: the simulated arm takes a red cube and drops it in a blue bin while the 3D view is turned with the mouse" width="100%">
  </picture>
</p>

<p align="center"><sub>Simulated arm, real speed.</sub></p>

See the arm in 3D from every side, with the pictures of its cameras and the values of its joints. The emergency stop
is on every page, and the Space key presses it.

## Or just ask

<p align="center">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/ask-still.webp">
    <img src="docs/media/ask.webp" alt="Someone writes “Put the cube in the bin” to the assistant and allows it to move the simulated arm, which then takes the cube and drops it in the bin" width="100%">
  </picture>
</p>

<p align="center"><sub>Simulated arm, sped up. The answers are real ones of Claude Sonnet 5.6. Filmed twice, this cost 1 and 4 cents.</sub></p>

Write what you want, in your own words and your own language. An assistant beside the 3D view does it with the
simulated arm:

- *"Put the cube in the bin."* The arm does it in front of you, and **Stop** ends it.
- *"Build a table with a small hammer and a tray."* It checks that the arm can do the task, corrects what does not
  fit, and saves the scene.
- *"Is this dataset ready to train? Why did my last test miss?"* It reads your datasets, trainings and results.
- *"Teach the arm to put the red cube in the tray. It should work 16 times out of 20."* It plans an experiment, makes
  the episodes, tests the models and goes on by itself, for days if needed. You approve the plan, and the price of
  every training.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/asked-dark.webp">
    <img src="docs/img/asked-light.webp" alt="The scene editor with a wooden table, a small hammer and a tray in reach of the simulated arm" width="80%">
  </picture>
</p>

<p align="center"><sub>The table that the assistant built for the second sentence.</sub></p>

There are two ways to have it:

- **In the panel:** `.venv/bin/armlab assistant setup` installs it and asks for an API key of
  [Anthropic](https://platform.claude.com/). **Its answers cost money.** It stops at the most you allow a month, $10
  at first. [More about it](docs/usage.md#the-assistant-in-the-panel)
- **In the AI app that you already use:** Claude Code, Claude Desktop or Codex, through
  [MCP](https://modelcontextprotocol.io), without another key. Open **Settings → AI apps**, press **Make a key**, and
  run the command that is shown there; it needs [uv](https://docs.astral.sh/uv/). An app cannot start a training.
  [How to connect it](docs/usage.md#connect-an-ai-app)

**Neither of them ever moves a real arm.** The simulated one moves only after you allow it. They cannot delete, upload
or spend on a training by themselves. What they read goes to the company behind the model. Pictures of your recordings
go there only if you switch that on; live camera pictures and whole videos never do.

## More pages

<table>
  <tr>
    <td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/img/scenes-dark.webp"><img src="docs/img/scenes-light.webp" alt="The Scenes page with two simulated tables: a cube and a bin, a pencil and a holder"></picture><br><b>Scenes</b>: put together the table that the simulated arm works on, and check that the arm can do the task.</td>
    <td width="50%"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/img/home-dark.webp"><img src="docs/img/home-light.webp" alt="The Home page with a large 3D arm and the next step"></picture><br><b>Home</b>: what is connected, how far you are, and what to do next.</td>
  </tr>
</table>

[docs/usage.md](docs/usage.md) describes every page. Much of it works in the terminal too: `armlab --help`.

## With real arms

Add LeRobot and PyTorch to the same folder, and open the panel again. In all that is a download of
about 400 MB on a Mac, 900 MB on Linux, and 3.3 GB on Linux with an NVIDIA card:

```bash
make arms
make start
```

Choose **Set up your arms** on the first page. The panel finds the ports and cameras and calibrates both arms, now
or later. Afterwards, open **Operate** and press **Connect**: the motors switch on and hold the arm where it is.

## Good to know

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

## What it works with

| | |
|---|---|
| Arms | SO-101 follower and leader |
| Cameras | USB cameras that OpenCV can open; one, several or none |
| Computer | Linux, macOS (Apple Silicon) or Windows 10/11, 64-bit |
| LeRobot | 0.7, on Python 3.12 or 3.13; `make arms` installs it. [Older ones](docs/install.md#from-python-310-or-lerobot-04) need arm-lab 0.2 |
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
- [The assistant](docs/usage.md#the-assistant-in-the-panel) in the panel, and [experiments](docs/usage.md#let-it-run-an-experiment) that it runs
- [AI apps](docs/usage.md#connect-an-ai-app): connect Claude or Codex; the [MCP server](mcp-bridge/README.md) behind it
- [Remote devices](docs/remote.md): SSH, starting at boot
- [Configuration](docs/configuration.md): device files, safety limits, scenes
- [Architecture](docs/architecture.md) and [protocol](docs/protocol.md): how it works inside
- [Contributing](CONTRIBUTING.md), [development](docs/development.md) and the [changelog](CHANGELOG.md)

Questions and ideas are welcome in [Discussions](https://github.com/mlihgenel/arm-lab/discussions). You do not
need an arm to contribute: the tests run without one.

## License

[Apache-2.0](LICENSE). Parts made by others, such as the 3D model of the arm, keep their own licenses: see
[NOTICE](NOTICE).
