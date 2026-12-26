# Remote devices

You can plug the arms into an edge device (a Jetson, a Raspberry Pi, a small PC) and work from
your laptop. The agent runs on the device; your browser talks to it through an SSH tunnel.

## Choose where to work: `armlab open`

```bash
armlab open                   # the last device; the first time, the simulated arm
armlab open --choose          # always the list
armlab open --demo            # the mock device, no hardware
armlab open --local so101     # a device file on this computer
armlab open --remote my-jetson
armlab open --list [--json]   # only print the choices
```

**The first time**, the panel opens on **Home** with a simulated arm. **Set up your arms** there finds the
arms of this computer when you want to use them. For a remote device, run `armlab open --choose`. No arm
moves and no motor is powered by this: press **Connect** when you are ready.

**After that**, `armlab open` goes straight to the device you opened last. If that device is gone
or cannot be opened, the list comes back with the reason.

**Another device:** disconnect the arms, then **Settings → Arms → Change device**, or run
`armlab open --choose`. Choosing another device on this computer stops the agent of the previous
one, but only an agent that `armlab start` or `armlab open` started, with its arms disconnected and
nothing being recorded. Anything else is left alone and the page says why.

**Other ports, cameras or calibration:** disconnect the arms, then **Settings → Arms → Change ports or cameras**.
Cancel goes back without changing the device file.

Keep the terminal open: it holds the device list and the SSH tunnel. Ctrl-C closes both; agents
keep running. While a remote agent records (or its state cannot be read), the page does not close
its tunnel, because a recording stops and discards its episode when the last panel goes away.
Ctrl-C does close it, so finish the recording first.

The list has the device files on this computer, the names in `remotes.yaml`, the plain `Host`
names from `~/.ssh/config` (patterns, negated names and quoted names are skipped, `Include` files
are not followed) and the demo. `targets.yaml`, where datasets are sent, is a different list. From
the page, SSH runs in batch mode: set up keys and the first host verification in a terminal
(`ssh NAME`) beforehand.

The page listens on `127.0.0.1` only and pairs like the panel. It sends only the id of a listed
choice, never a path, port or command. `--web-port` picks its port and `--no-browser` prints its
one-time link instead. The last choice is kept as a kind and a name in `last-open.json` in the
state folder.

Without a desktop (an SSH session, no display) `armlab open` shows a menu in the terminal instead:
Up/Down and Enter, or a numbered list where the terminal does not understand cursor keys.
`--web` uses the page even there. `--demo`, `--local` and `--remote` open directly and never stop
the agent of another device you set up. An agent that an older or another copy of arm-lab started is
replaced while no arm is connected: its panel would be the other one. A busy port without an agent record starts nothing.

Two `open` or `connect` commands do not start at the same time: the second one says so and
starts nothing. A second tunnel to the same remote agent, or on the same local port, is refused
while the first is open. `armlab status --json` prints the agent's state for scripts; the device
name in it comes only from the record `armlab start` wrote, so an agent started by hand or as a
service shows `"device": null`, and `connect` with a device name refuses to guess.

## Why loopback and a tunnel

The agent accepts loopback addresses only, with `127.0.0.1` as the default. The local
port forward also binds to `127.0.0.1`. SSH carries panel traffic to the authenticated device.
A one-time pairing link grants access to the browser on the forwarded port.

## Set up the device once

On the device, install arm-lab with LeRobot ([install.md](install.md): `make arms`, or the guarded
installer on a Jetson). Clone it into the home folder: `armlab connect` finds it in `~/arm-lab` by itself, and
anywhere after `make link`. You can set up the arms from your laptop: the first
`armlab connect` to a device without a device file opens the setup in the panel, and the
ports and cameras it finds are the ones on the device. In a terminal on the device, `armlab setup`
does the same; `armlab doctor` checks the result.

Make sure you can `ssh` to the device from your laptop without a password prompt (use SSH keys).
Verify and register the device's host key with OpenSSH before using `armlab connect`.
Configure an alias in `~/.ssh/config` if you want a short name for the device.

```
Host my-jetson
    HostName jetson.local
    User me
```

## Connect from your laptop

The laptop does not need LeRobot: `make start` ([install.md](install.md#in-a-folder-of-its-own)) is enough. It can run Linux, macOS or Windows
(Windows 10 and 11 include the OpenSSH client). The device runs Linux or macOS: `armlab connect`
starts the agent with POSIX shell commands, so it cannot start one on a Windows computer. With
the arms plugged into a Windows computer, run `armlab serve` there instead.

```bash
armlab connect my-jetson
```

This does three things:

1. Runs `armlab start` on the device over SSH (nothing happens if the agent already runs).
2. Opens a tunnel from `127.0.0.1:8000` on your laptop to `127.0.0.1:8000` on the device.
3. Gets a one-time browser link through SSH and opens it. The panel takes control when no other tab has it.

Press Ctrl-C to close the tunnel. The agent keeps running on the device.
Use matching arm-lab versions on the device and the laptop. If pairing fails after an upgrade,
restart the running agent with the matching version once it's safe to park the arm.

| Option | Meaning |
|---|---|
| `--device NAME` | Device (file) to use on the remote computer |
| `--port N` | Agent port on the remote (default 8000) |
| `--local-port N` | Port on your laptop (default: same as `--port`) |
| `--remote-env CMD` | Shell command to run before `armlab` on the remote side |
| `--no-start` | Only open the tunnel; do not start the agent |
| `--stop-on-exit` | Stop the remote agent when you close the tunnel |
| `--setup` | Rarely needed (a device without a device file opens setup by itself): runs `armlab setup --web` there, for example to add a second device. Refuses when an agent already runs there (stop it first). Ctrl-C ends it, also after Save. |
| `--no-browser` | Print the one-time link for a local browser. It expires after 90 seconds. |

If `armlab` is not on the device's default `PATH` (it is in a conda environment or a venv), tell
`connect` how to activate it:

```bash
armlab connect my-jetson --remote-env 'conda activate lerobot'
armlab connect my-jetson --remote-env 'source ~/venvs/lerobot/bin/activate'
```

`--stop-on-exit` stops the agent, and stopping parks the arm (it moves to the rest pose and the
motors are released). Because that is a physical movement, it is never done automatically. Use
the flag only when you expect it.

## `remotes.yaml`

To avoid typing the options, put them in `<config>/remotes.yaml`
([configuration.md](configuration.md#remotesyaml)):

```yaml
my-jetson:
  ssh: me@jetson.local
  activate: conda activate lerobot
  device: so101
  port: 8000
```

Then `armlab connect my-jetson` is enough. Command-line options override the file.

`activate` and `--remote-env` are shell commands that run on the device as your user, so
`remotes.yaml` is trusted like a startup script: anyone who can edit it can run commands on the
device. armlab does not sanitise these values.

## Managing the agent on the device

These commands run on the device (or over `ssh my-jetson '...'`):

| Command | Does |
|---|---|
| `armlab start` | Start the agent in the background (`--device`, `--port`, `--safety`). Without any device file it starts in setup |
| `armlab status` | Say whether it runs |
| `armlab logs -f` | Show the log (`-n N` lines, `-f` to follow) |
| `armlab stop` | Stop it. The agent parks the arm and closes any open dataset first. `--timeout` is the wait in seconds for a clean exit before the agent is killed |
| `armlab restart` | Stop, then start |

A second `start` while an agent runs does nothing. If the port is taken by something else,
`start` refuses; free the port or pass `--port`.

## Start at boot (optional)

On Linux with systemd you can run the agent as a user service:

```bash
armlab service install --device so101     # writes ~/.config/systemd/user/armlab.service
loginctl enable-linger $USER                # start at boot without a login (add sudo if it is refused)
armlab service show                       # print the unit without installing
armlab service uninstall
```

An always-running agent holds the serial ports, so no other LeRobot tool can use them while it
runs. Use a service only on a device that is dedicated to the robot. Stopping the service still
parks the arm. Logs: `journalctl --user -u armlab`.

## Resources and network

- The agent loads LeRobot and PyTorch in the background when it starts, so it holds a few hundred
  MB even before you press Connect.
- The live pictures are the main cost. Lower the rate (10 or 2) or the width (320) under
  **Live view** on Operate, on a slow link or a busy CPU. Recording is not affected.
  **Diagnostics → Computer** shows the CPU load on the device.
- Wi-Fi power saving can cause stutter in the preview and late status updates. On Linux you can
  turn it off for the interface (for example `sudo iw dev wlan0 set power_save off`). A wired link
  is better for recording sessions.
- If the tunnel drops while a recording runs, the agent waits 10 seconds, then discards the episode
  in progress and closes the dataset (finished episodes are kept) ([usage.md](usage.md#if-the-browser-disconnects)).

## Send datasets to a GPU machine

This is the other direction: the computer with the robot copies a dataset to another one.

Sending refuses an unknown or changed host key. Connect once with `ssh` first and check the fingerprint, so the key is in `known_hosts`.

1. On the robot computer, make a key and put it on the GPU machine, so that no password is asked:

   ```bash
   ssh-keygen -t ed25519          # if there is no key yet
   ssh-copy-id user@gpu-machine
   ```

2. Describe the machine in `targets.yaml` in the configuration folder (`~/.config/armlab/`,
   Windows: `%APPDATA%\armlab\`):

   ```yaml
   gpu-box:
     ssh: user@gpu-machine        # or an alias from ~/.ssh/config
     datasets_dir: ~/datasets     # default: armlab-datasets in the home folder
     activate: source ~/lerobot/.venv/bin/activate   # optional, used by the check
   ```

3. Test it: `armlab targets check gpu-box`.

Datasets arrive as `<datasets_dir>/<name>`; rsync is used when both computers have it (an
interrupted copy then resumes), otherwise tar over SSH.
