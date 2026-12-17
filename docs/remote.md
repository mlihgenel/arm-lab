# Remote devices

You can plug the arms into an edge device (a Jetson, a Raspberry Pi, a small PC) and work from
your laptop. The agent runs on the device; your browser talks to it through an SSH tunnel.

## Choose where to work: `armlab open`

```bash
armlab open                   # a menu: Up/Down and Enter (q cancels)
armlab open --demo            # the mock device, no hardware
armlab open --local so101     # a device file on this computer
armlab open --remote my-jetson
armlab open --list [--json]   # only list the choices
```

Without a terminal that understands cursor keys (a pipe, a dumb terminal, Windows outside
Windows Terminal) the menu is a numbered list instead.

The menu lists the device files on this computer, the names in `remotes.yaml`, the plain `Host`
names from `~/.ssh/config` (patterns, negated names and quoted names are skipped, `Include` files
are not followed) and the demo. With no device file on this computer it offers `armlab setup`. `targets.yaml`, where datasets
are sent, is a different list. Remote choices run `armlab connect`, so keys and the first
host verification stay in your terminal. An agent that already runs on this computer is used
when its device file is the one you ask for (the demo is always the built-in file). A busy port without
an agent record starts nothing. For another device, `open` refuses and tells you to run
`armlab stop`: stopping parks the arm, so it is never done for you.

`armlab open --web` shows the same list on a start page in the browser (`--web-port` picks its
port, `--no-browser` prints its one-time link instead). The page listens on `127.0.0.1` only and
pairs like the panel. It sends only the id of a listed choice, never a path, port or command.
Opening a choice gives a one-time panel link. A remote choice uses SSH in batch mode: set up
keys and the first host verification in a terminal (`ssh NAME`) beforehand. Without a device
file on this computer it can start the setup page. The launcher owns the tunnel or setup page
it opened and closes it on Close, Exit or Ctrl-C; agents keep running. While a remote agent
records (or its state cannot be read) its tunnel is not closed and no other choice is opened,
because a recording stops and discards its episode when the last panel goes away.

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

On the device, install arm-lab with LeRobot ([install.md](install.md); use the guarded
installer on a Jetson), then:

```bash
armlab setup
armlab doctor
```

Make sure you can `ssh` to the device from your laptop without a password prompt (use SSH keys).
Verify and register the device's host key with OpenSSH before using `armlab connect`.
Configure an alias in `~/.ssh/config` if you want a short name for the device.

```
Host my-jetson
    HostName jetson.local
    User me
```

## Connect from your laptop

The laptop needs only `pip install arm-lab` (no LeRobot). It can run Linux, macOS or Windows
(Windows 10 and 11 include the OpenSSH client). The device runs Linux or macOS: `armlab connect`
starts the agent with POSIX shell commands, so it cannot start one on a Windows computer. With
the arms plugged into a Windows computer, run `armlab serve` there instead.

```bash
armlab connect my-jetson
```

This does three things:

1. Runs `armlab start` on the device over SSH (nothing happens if the agent already runs).
2. Opens a tunnel from `127.0.0.1:8000` on your laptop to `127.0.0.1:8000` on the device.
3. Gets a one-time browser link through SSH and opens it. Choose **Take control** in the panel.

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
| `--setup` | Set up the arms on the remote computer from this browser: runs `armlab setup --web` there instead of the agent. Refuses when an agent already runs there (stop it first). Ctrl-C ends the setup page. |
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
| `armlab start` | Start the agent in the background (`--device`, `--port`, `--safety`) |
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

- LeRobot and PyTorch load only when you press Connect. An idle agent uses little memory.
- The preview is the main cost. Lower the rate (10 or 2 fps) or the width (320 px) in the camera
  header on a slow link or a busy CPU. Recording is not affected. The CPU readout under the camera
  shows the load on the device.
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
