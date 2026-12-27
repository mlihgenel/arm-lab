# arm-lab MCP bridge

This stdio server lets an MCP client use the tools available to one arm-lab
key. Tool definitions, instructions and permissions come from the local agent.
The bridge runs separately from the robot environment and needs Python 3.11+.

## Connect

Create a key in **Settings → AI apps** of the panel. Choose **Look** for read
access. The panel then shows the command that connects your app; that is all
you need. The command contains the key and may stay in your shell history.
Keep the key out of shared settings and version control. Tool responses,
including images, may be sent to the AI provider by your client.

By hand: install with `uv tool install .` from this directory, and let the
client launch `arm-lab-mcp` with `ARMLAB_KEY` in its environment. The default `ARMLAB_URL` is
`http://127.0.0.1:8000`. For a local tunnel, use its HTTP loopback address.
The bridge connects directly, ignores proxy settings and refuses redirects.

If arm-lab is offline, the client sees only `arm_lab_check`. Start arm-lab
and the bridge will notify the client when the tools are ready. Refresh the
tool list manually if the client ignores notifications. After an update of
arm-lab, connect the server again in your client: it reads the tools and the
guidance only when it connects.

A tool may take up to five minutes (comparing large datasets), and the bridge
waits for it. A client may give up earlier: Codex does after 60 seconds, unless
`~/.codex/config.toml` says `tool_timeout_sec = 330` under
`[mcp_servers.arm-lab]`.

The bridge sends its key to whatever answers at `ARMLAB_URL` on this computer.
Delete the key in **Settings → AI apps** if you do not trust what ran there.

## Test locally

Run in this directory. The tests launch the installed command over stdio
and use temporary loopback ports with a fake agent.

```sh
uv venv --python 3.12
uv pip install -e . pytest
uv run --no-sync python -m pytest -q
```
