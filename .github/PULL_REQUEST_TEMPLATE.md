## Summary

<!-- Briefly explain what this pull request changes and why. -->

## Related issue

<!-- Optional: Fixes #123 -->

## How it was tested

- [ ] `uv run ruff check .`
- [ ] `uv run ruff format --check .`
- [ ] `uv run pytest`
- [ ] Tested interactively in the panel with the mock device (`armlab serve --device mock`)
- [ ] Tested on real hardware *(describe OS, LeRobot version, and arms below if checked)*

<!-- Notes on testing, edge cases, or screenshots for UI changes -->

## Checklist

- [ ] No build step, bundler, or CDN links added to the web panel
- [ ] LeRobot imports remain lazy (mock device works without LeRobot installed)
- [ ] Safety behavior (`ESTOP`, park/hold, loopback-only binding) is preserved
- [ ] Docs updated and `CHANGELOG.md` (`## Unreleased`) updated for user-visible changes
