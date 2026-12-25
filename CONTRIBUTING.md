# Contributing

Thanks for helping. This file lists the rules that keep the project safe and easy to install. Set
up and commands are in [docs/development.md](docs/development.md).

## Rules

- **English only** for code, comments, commit messages, issues and docs.
- **Users never need Node.** The panel is TypeScript in `web/`, and its compiled files in
  `armlab/web/static/app/` are committed: build them last, right before a merge, and never edit or
  merge them by hand. The old panel at `/old` is plain HTML, CSS and JavaScript with a vendored
  Alpine.js; it gets only fixes and goes away in the next version. No CDN links in either.
- **Only the hardware worker touches hardware.** The web layer turns requests into commands and
  reads status snapshots. See [docs/architecture.md](docs/architecture.md).
- **LeRobot imports are lazy** and live only in `armlab/hw/lerobot_backend.py`,
  `armlab/hw/lerobot_compat.py` and `armlab/recording.py`. Importing `armlab` and running the
  mock device must work without LeRobot installed. A difference between the supported LeRobot
  lines goes into `lerobot_compat.py`, and both lines are tested (`docs/development.md`).
- **The server binds loopback only.** Do not add an option to listen on other interfaces.
- **Never commit** datasets, logs, model weights, calibration files, tokens or other secrets,
  or personal host names, serial numbers and paths.
- **Keep docs in sync with behaviour.** A change to a flag, a file, a default or a panel control
  updates the matching page in `docs/`, and adds an entry under `## Unreleased` in `CHANGELOG.md`
  for user-visible changes. See [docs/releasing.md](docs/releasing.md) for the versioning and
  release process.
- **Safety first.** A change that can move an arm needs a test with the mock device, and the
  default must be the cautious one.

## Where to start

New to the codebase? Good ways to help right away:

- Browse open issues labeled
  [`good first issue`](https://github.com/mlihgenel/arm-lab/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22)
  or [`help wanted`](https://github.com/mlihgenel/arm-lab/issues?q=is%3Aissue+is%3Aopen+label%3A%22help+wanted%22).
- Test `arm-lab` on real hardware (especially Windows, macOS with LeRobot 0.7, or Raspberry Pi) and
  submit a **Hardware Verification Report** issue.
- Improve documentation, error messages, or edge-device install notes.
- You do not need physical arms to contribute: `armlab open --demo` and the full test suite run on
  the built-in mock device.

## Before a pull request

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Keep pull requests small and focused, and describe what you tested, and whether you tried it on
real arms.

## Community and security

- Participation is governed by our [Code of Conduct](CODE_OF_CONDUCT.md).
- To report a security vulnerability privately, see [SECURITY.md](SECURITY.md).

## License

By contributing, you agree that your contributions are licensed under the
[Apache License, Version 2.0](LICENSE), like the rest of the project.
