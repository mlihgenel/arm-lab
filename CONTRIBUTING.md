# Contributing

Thanks for helping. This file lists the rules that keep the project safe and easy to install. Set
up and commands are in [docs/development.md](docs/development.md).

## Rules

- **English only** for code, comments, commit messages, issues and docs.
- **No build step for the panel.** It is plain HTML, CSS and JavaScript with a vendored
  Alpine.js. Do not add npm, bundlers or CDN links.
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

## Before a pull request

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

Keep pull requests small and focused, and describe what you tested, and whether you tried it on
real arms.

## License

By contributing, you agree that your contributions are licensed under the
[Apache License, Version 2.0](LICENSE), like the rest of the project.
