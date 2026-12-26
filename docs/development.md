# Development

## Setup

```bash
git clone https://github.com/mlihgenel/arm-lab.git && cd arm-lab
uv sync --extra dev          # Python 3.12, dependencies and dev tools into .venv
```

`make start` and `make arms` use the same `.venv` and add to it. `uv sync` removes again what they added, unless you
name it too: `uv sync --extra dev --extra sim`.

LeRobot is not needed for development. Add it only to test real hardware or the real dataset
writer: `uv sync --extra dev --extra lerobot`. That installs the LeRobot 0.7 line on Python 3.12;
to test the 0.4 line as well, use a second environment on Python 3.10:

```bash
UV_PROJECT_ENVIRONMENT=.venv-0.4 uv sync --python 3.10 --extra dev --extra lerobot
.venv-0.4/bin/python -m pytest -q tests/test_lerobot_recording.py tests/test_unplug.py
```

## Run with the mock device

```bash
uv run armlab serve --device mock
```

The mock device simulates both arms and a camera. Inject faults with `--mock-fault`
(comma-separated):

```bash
uv run armlab serve --device mock --mock-fault overtemp,slow_save
```

| Fault | Simulates |
|---|---|
| `overtemp` | A servo that overheats |
| `undervolt` | A low supply voltage |
| `calib_mismatch` | A calibration file that differs from the motors |
| `camera_stall` | A camera that stops delivering frames (`camera_stall:NAME` stops only the camera with that name) |
| `camera2_stall` | Every camera but the first stops delivering frames |
| `camera_open_fails` | The cameras after the first cannot be opened |
| `policy_dies`, `policy_hangs`, `policy_nan`, `policy_slow` | A practice model whose process ends, never answers, answers with a value that is not a number, or takes six seconds |
| `port_swap` | Follower and leader ports swapped (voltages out of range) |
| `slow_save` | A slow episode save |

Without `--device mock`, `armlab serve` uses your configured device; point `ARMLAB_CONFIG_DIR`, `ARMLAB_DATA_DIR` and
`ARMLAB_STATE_DIR` at a temporary folder to keep experiments out of your real files.

## Tests and lint

```bash
uv run pytest                      # no hardware needed
uv run ruff check .
uv run ruff format --check .
```

Run all three before you open a pull request. Hardware is never needed by the tests; the mock
backend covers the worker, the state machine and the web layer.

## Layout

| Path | Contents |
|---|---|
| `armlab/cli/` | The `armlab` command: setup, doctor, daemon, remote, service, dataset, jobs, send, targets, panel, launcher |
| `armlab/agent/` | The `serve` entry point |
| `armlab/worker.py`, `state.py`, `motion.py`, `safety.py` | The hardware worker, state machine, smooth moves, safety rules |
| `armlab/hw/` | Hardware backends: `mock.py`, `lerobot_backend.py` |
| `armlab/recording.py`, `datasets_tools.py` | Dataset writing, listing, validation and repair |
| `armlab/jobs/` | Background jobs: the queue, the runner process and the job kinds |
| `armlab/hub.py`, `targets.py`, `transfer_files.py` | Sending a dataset to the Hugging Face Hub or over SSH |
| `armlab/web/` | FastAPI app, the compiled panel (`static/app/`) and the old one |
| `armlab/paths.py`, `config.py` | Folders, device and safety configuration |
| `web/` | Source of the panel (React, TypeScript), compiled to `armlab/web/static/app/` |
| `tests/` | pytest tests |

Read [architecture.md](architecture.md) before you change the worker or the web layer. Its rules
(one thread owns the hardware, the web layer never touches hardware, LeRobot imports are lazy)
are what keep the control loop safe. The wire formats are in [protocol.md](protocol.md).

## The panel (`web/`)

It needs Node 24, only to work on it: the compiled files are in the repository, so users and
robots never need Node. Start an agent with the mock device on port 8765 (see above), then:

```bash
cd web
npm ci
npm run dev        # http://127.0.0.1:5173, every other request goes to the agent
armlab panel --port 8765 --local-port 5173 --url   # a link that pairs the browser with it
```

| Command | What it does |
|---|---|
| `npm test`, `npm run lint` | Unit tests; types of imports, layers and raw joint names |
| `npm run build` | Type check, then the compiled panel, the licences and the digest of the source |
| `npm run e2e` | Playwright against the compiled panel and mock agents: build first. Uses the installed Chrome |
| `npm run types` | `src/api/types.gen.ts` from `schema.json`; first `uv run python tools/export_schema.py` after a change to `armlab/protocol.py` to the commands each state allows (`armlab/state.py`) or to the shapes of a scene (`armlab/sim/scenefile.py`, `scenebuild.py`). After a change to `newScene` in the editor: `UPDATE_FIXTURES=1 npx vitest run src/pages/scenes/draft.test.ts` |

Layers, checked by the linter: `pages` use `stage` (3D view and cameras) and `shell`, which use `ui`,
`state` and `api`. All text is
in `src/text/en.ts`, all colours are in `src/styles/tokens.css`. `http://127.0.0.1:5173/#/dev/gallery`
shows every component.

Commit the compiled files only in the last commit before a merge. In a conflict, build again. CI
compares the digest in `build.json` with the source (`tests/test_web_build.py`).

## The old panel has no build step

This is about the old panel at `/old`. It gets only fixes and will be removed in the next version; the
panel at `/` is described [above](#the-panel-web).

It is plain files: the markup in `armlab/web/templates/`, and in `armlab/web/static/` the
`style.css`, the scripts in `js/` and a vendored `alpine.min.js` (Alpine.js). There is no npm,
bundler or transpiler. Edit a style or a script, reload the browser. Do not add a build step or a
CDN link; the panel must work offline on an edge device.

`templates/index.html` is the frame of the page. Each line `<!-- include: pages/control.html -->`
is replaced by that file (`armlab/web/page.py`): `shell/` holds the sidebar, top bar and banners,
`pages/` one file per page, `parts/` what several pages share. The agent does this once, when it
starts, so restart it after a change to the markup. The camera image and the 3D view exist once in
the page and are shown or hidden, never moved or built again: that would restart the stream.

The scripts in `js/` are classic scripts that share one global scope, loaded in the order
`templates/index.html` lists them: `strings.js` (all text), `state.js` (constants and the allowed-command
mirror of `armlab/state.py`), `telemetry.js` (animation loop, clock, audio), then one script per
topic that adds methods to the Alpine component (`router.js` chooses the page), and `panel.js`
that assembles it. `theme.js` runs first, in the head, so the theme applies before the first
paint.

The 3D view (`js/arm3d/`) is the one ES module; the page maps `three` to the vendored copy in
`vendor/three/` with an import map. Its model files in `assets/so101/` are built from the
SO-ARM100 simulation files with `tools/build_arm_assets.py` (see its docstring). Joint values map
to URDF angles in `js/arm3d/mapping.mjs`.

The simulated arm is as late as a real one (`GOAL_DELAY_S` in `armlab/sim/scene.py`).
`tools/measure_sim_response.py` compares it with a recording of a real arm. Code that puts the
simulated arm in a pose must call `scene.hold`, or goals of zero are still on their way to its
motors.

User-visible text lives in the `T` object in `js/strings.js`. Add new strings there rather than in
the markup or in the middle of the code, and keep them in English.

## Docs

When behaviour changes, update the docs in the same pull request. `docs/` is the user-facing
description; if a flag, file or default changes, its table in [configuration.md](configuration.md)
or the page that mentions it must change too.
