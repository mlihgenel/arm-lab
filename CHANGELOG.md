# Changelog

## 0.1.0 (unreleased)

First release as arm-lab.

- Web panel and agent for LeRobot SO-101 arms: teleoperation, user-paced LeRobot v3 dataset
  recording, live camera preview with selectable rate and size, health and calibration checks,
  emergency stop, rest pose and park.
- `armlab` command: `setup`, `doctor`, `devices`, `serve`, `start/stop/restart/status/logs`,
  `connect` (run the agent on an edge device over SSH) and an optional `service`.
- Files in XDG folders (`~/.config/armlab`, `~/.local/share/armlab`, `~/.local/state/armlab`);
  built-in mock device; LeRobot is loaded only on the first connect.
- Datasets recorded with the earlier private version (sidecar `meta/robotlab.json`) are still
  listed with their metadata.
