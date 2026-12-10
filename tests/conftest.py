"""Keep tests away from the real ~/.config, ~/.local/share and ~/.local/state.

Set at import time (before any test module loads a device file, whose dataset root defaults to
the data directory) to one temporary folder per test session.
"""

from __future__ import annotations

import os
import tempfile

_ROOT = tempfile.mkdtemp(prefix="armlab-tests-")
for _name in ("CONFIG", "DATA", "STATE"):
    os.environ[f"ARMLAB_{_name}_DIR"] = os.path.join(_ROOT, _name.lower())
