# arm-lab assistant

The assistant of the arm-lab panel: one process that talks to the model provider and uses the
tools of the running agent. arm-lab starts and ends it; nobody has to run it by hand. It has an
environment of its own, so that its packages and those of LeRobot never meet.

It gets the key of the provider and a key of the agent on stdin, keeps nothing, and connects to
two places only: the provider and the agent on this computer. How they talk is in
[docs/protocol.md](../docs/protocol.md).

## Test locally

The tests use a provider that stands in for the real one. They cost nothing and need no key.

```sh
uv run pytest -q
```
