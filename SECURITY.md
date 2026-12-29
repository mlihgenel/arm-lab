# Security Policy

## Supported Versions

Security and safety fixes are applied to `main` and the latest minor release line:

| Version | Supported |
|---|---|
| `0.2.x` | Yes |
| `main` | Yes |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues or discussions.

Use GitHub's private vulnerability reporting instead:
[Report a vulnerability](https://github.com/mlihgenel/arm-lab/security/advisories/new)

Include as much detail as possible to reproduce the issue (OS, Python version, affected endpoint or
CLI command, and proof of concept). We aim to acknowledge reports within a few days and coordinate
a fix before public disclosure.

## Scope

Examples of issues that belong in private security reports:

- Bypassing loopback-only binding, Origin/Host checks, Content-Security-Policy, or one-time tab
  pairing authentication
- Exposure or leakage of Hugging Face tokens, SSH keys, or local file paths/contents outside
  configured roots
- Command injection, path traversal, or host-key verification bypasses in SSH/rsync delivery
- The key of an AI app opening anything besides `/api/assistant/tools` and `/api/assistant/call`, use of
  it from a web page, or a tool that does more than
  [docs/usage.md](docs/usage.md#connect-an-ai-app) says. That a model follows instructions written in
  a dataset is expected; that arm-lab then lets it do harm is a vulnerability
- Recorded pictures reaching an AI app without the separate pictures permission
- A suggestion of an AI app starting a training, or getting its approval, without a person
- An AI app writing into a dataset that is there already (it can only make new simulated ones, at most
  100 episodes with one call), or reading folders, destinations or approvals of a job
- An AI app starting more than one simulated test at a time, choosing test seeds, running a final
  test (except the one that ends an experiment a person started), or reading raw test seeds or file paths from job or round results
- An experiment beginning without a person, going past what its plan allows (episodes, trainings, dollars,
  days), being paid for a training that no person approved in its form, going on after E-STOP or **Pause**,
  or merging datasets that its own steps did not make
- An AI app moving, connecting or releasing a real arm in any way (also a real leader of the simulated
  arm), or doing so with the simulated one while no person allows it in the panel
- The key of the model provider for the assistant in the panel being told by a route, a log or a chat, or
  accepted over HTTP
- The assistant in the panel starting what a card asks about without a person who presses it, or something
  else than the card showed, going on after Stop, or sending a request beyond the monthly limit
- Unintended arm motion, emergency-stop (`ESTOP`) bypass, or safety-guard regressions

## Physical Safety Note

> [!WARNING]
> **A software emergency stop is not a physical safety device.** Even when working as designed,
> the panel stop depends on the host OS, USB serial link, and agent process. Always keep the
> follower arm's power supply within reach and never leave a powered arm unattended.

Bugs that affect physical arm safety (`ESTOP`, park/hold behavior, temperature/voltage guards, or
port-swap detection) are treated as highest priority. If a safety bug has no security-exploitation
angle and needs open community visibility so users can avoid it, you may also open a public bug
report.
