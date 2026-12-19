# Releasing arm-lab

arm-lab follows [Semantic Versioning](https://semver.org/) and PEP 440 version numbers.

## Versioning policy (`0.x` vs `1.0`)

- **`0.x` (current alpha/beta phase):** The project is under active development. Device YAML,
  panel protocol and dataset sidecar formats may still evolve.
  - **Minor (`0.Y.0`):** A completed roadmap milestone, a meaningful set of user-visible features,
    or a breaking change (always called out under **Breaking** in `CHANGELOG.md`).
  - **Patch (`0.Y.Z`):** Important bug fixes or safety/compatibility fixes for the current minor
    release.
  - **Pre-release (`0.Y.0a1`, `0.Y.0b1`, `0.Y.0rc1`):** Optional early testing before a risky
    change; automatically marked as a GitHub pre-release.
- **`1.0.0`:** Reserved for when the device configuration, panel protocol and dataset metadata
  schema are stable, the core Hub/training workflow is complete, and real hardware has been
  verified across Linux/Jetson, macOS and Windows.

## When NOT to cut a release

Do **not** cut a release on every commit, push or merged pull request:

- Day-to-day feature and bugfix PRs merge into `main` while `pyproject.toml` stays on the next
  development version (`0.X.0.dev0`).
- Each user-visible PR adds a concise entry under `## Unreleased` in `CHANGELOG.md` (grouped under
  `Added`, `Changed`, `Fixed`, `Security`, or `Breaking`).
- Documentation-only, refactor or internal test changes do not trigger a release.

## Release checklist

### 1. Pre-release verification
- Confirm `CI` and `LeRobot` workflows are green on `main`.
- When changes touch hardware, control loop or recording, run a quick real-arm smoke check:
  `armlab doctor` → Connect → teleop → E-STOP (`Space`) → record 1 short episode →
  `armlab dataset validate` → Park.

### 2. Cut the release commit
1. Update `version` in `pyproject.toml` from `0.X.0.dev0` to `0.X.0` (or `0.X.Y`).
2. Run `uv lock` so `uv.lock` records the matching package version.
3. In `CHANGELOG.md`, rename `## Unreleased` to `## 0.X.0 (YYYY-MM-DD)` and verify the notes:
   ```bash
   uv run python tools/release_notes.py --check-tag v0.X.0
   ```
4. Run the full checks:
   ```bash
   uv run ruff check .
   uv run ruff format --check .
   uv run pytest -q
   ```
5. Commit as `Release 0.X.0` and merge to `main`.

### 3. Tag and publish
Create an annotated tag on `main` and push it:

```bash
git tag -a v0.X.0 -m "Release 0.X.0"
git push origin v0.X.0
```

Pushing a `v*` tag triggers [`.github/workflows/release.yml`](../.github/workflows/release.yml),
which:
1. Verifies the tag matches `pyproject.toml` and `CHANGELOG.md`,
2. Runs lint and the test suite,
3. Builds the wheel, sdist and `SHA256SUMS.txt`,
4. Smoke-tests the built wheel in a clean environment on Linux, macOS and Windows,
5. Publishes the GitHub Release with the extracted changelog notes and attached artifacts.

### 4. Start the next development cycle
Immediately after publishing, bump `pyproject.toml` to the next `.dev0` version (for example
`0.2.0.dev0`), run `uv lock`, and add an empty `## Unreleased` section at the top of
`CHANGELOG.md`.

## Patch / hotfix releases

If a critical fix is needed on an older minor release while `main` has moved on:
1. Branch `release/0.X` from tag `v0.X.0`.
2. Cherry-pick the fix, update `pyproject.toml` to `0.X.1` and `CHANGELOG.md`.
3. Tag `v0.X.1` on the release branch and push the tag.
