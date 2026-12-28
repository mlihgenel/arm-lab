"""``armlab assistant``: install the assistant of the panel and give it a key of the provider.

The key is typed here, in a terminal, and nowhere else: the agent takes none over HTTP."""

from __future__ import annotations

import argparse
import getpass
import os
import re
import shutil
import subprocess
import sys

NO_SOURCE = "The assistant is installed from a clone of arm-lab. See docs/install.md."
NO_UV = "uv was not found. See https://docs.astral.sh/uv, then try again."


def add_arguments(p: argparse.ArgumentParser) -> None:
    sub = p.add_subparsers(dest="action", metavar="<action>", required=True)
    s = sub.add_parser("setup", help="install it, or its new version, and ask for the key")
    s.add_argument("--new-key", action="store_true", help="ask for the key again")
    sub.add_parser("status", help="say whether it is installed, which key it uses and what it cost")


def run(args: argparse.Namespace) -> int:
    try:
        return _status() if args.action == "status" else _setup(args.new_key)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _setup(new_key: bool) -> int:
    from armlab.assistant import setup

    source, uv = setup.source(), shutil.which("uv")
    if source is None:
        raise ValueError(NO_SOURCE)
    if uv is None:
        raise ValueError(NO_UV)
    print("Installing the assistant in an environment of its own ...", flush=True)
    command = [uv, "sync", "--project", str(source), "--frozen", "--no-default-groups"]
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", setup.VARIABLE)}
    env["UV_PROJECT_ENVIRONMENT"] = str(setup.environment())
    if (code := subprocess.run(command, env=env, check=False).returncode) != 0:
        print(f"error: uv ended with {code}. Nothing else was changed.", file=sys.stderr)
        return 1
    setup.mark_installed(source)
    if os.environ.get(setup.VARIABLE, "").strip():
        print(f"It uses the key in {setup.VARIABLE}, while that is set where the agent starts.")
    elif new_key or setup.api_key() is None:
        setup.save_key(_ask())
        print(f"The key is in {setup.key_file()}. Only your user can read it.")
    print("Ready. It is in the panel, under Operate. What it asks the model is paid with your key.")
    return 0


def _ask() -> str:
    if not sys.stdin.isatty():
        raise ValueError("The key is only taken from a terminal. Run this command in one.")
    print("It needs a key for the Claude API: https://platform.claude.com, API keys.")
    key = getpass.getpass("Key (it is not shown): ").strip()
    if not re.fullmatch(r"sk-ant-[\w-]{10,300}", key, re.ASCII):
        raise ValueError("This is no key of Anthropic: those begin with sk-ant-. None was saved.")
    return key


def _status() -> int:
    from armlab import paths
    from armlab.assistant import room, setup, spending

    there = setup.state()
    installed = setup.command() is not None
    print(f"installed  {'yes' if installed else 'no, or an old version: armlab assistant setup'}")
    if os.environ.get(setup.VARIABLE, "").strip():
        key = f"from {setup.VARIABLE}"
    else:
        key = f"from {setup.key_file()}" if setup.api_key() else "none: armlab assistant setup"
    print(f"key        {key}")
    folder = paths.state_dir() / "assistant"
    settings = room.read_settings(folder / "chat.json")
    used = spending.Ledger(folder / "spent.jsonl").month()
    print(f"model      {settings.model}")
    print(f"this month about ${used:.2f} of ${settings.monthly_usd:g}")
    return 0 if there == "ready" else 1
