"""Keep tests away from the real ~/.config, ~/.local/share and ~/.local/state, and from the
Hugging Face login and cache of this computer.

Set at import time (before any test module loads a device file, whose dataset root defaults to
the data directory) to one temporary folder per test session.
"""

from __future__ import annotations

import os
import tempfile

_ROOT = tempfile.mkdtemp(prefix="armlab-tests-")
for _name in ("CONFIG", "DATA", "STATE"):
    os.environ[f"ARMLAB_{_name}_DIR"] = os.path.join(_ROOT, _name.lower())
os.environ["HF_HOME"] = os.path.join(_ROOT, "hf")
for _name in ("HF_TOKEN_PATH", "HF_TOKEN", "HUGGING_FACE_HUB_TOKEN"):
    os.environ.pop(_name, None)

import pytest  # noqa: E402

from armlab import oscompat  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _high_res_timer():
    """Like the agent: Windows sleeps in 1 ms steps, so loop-rate tests measure the code."""
    with oscompat.high_res_timer():
        yield
