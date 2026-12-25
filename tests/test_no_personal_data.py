"""Guard against local paths, e-mails or hardware serials in tracked files.

The patterns are generic (home folders, e-mail addresses, adapter serial numbers), so this test
never has to name a person.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = {
    "home folder path": re.compile(r"(/Users/|/home/)[a-z][\w.-]*/"),
    "e-mail address": re.compile(r"[\w.+-]+@(gmail|outlook|hotmail|yahoo|icloud)\.com", re.I),
    "USB adapter serial": re.compile(r"Single_Serial_[0-9A-F]{8,}"),
    "personal conda path": re.compile(r"miniforge3|miniconda3|anaconda3"),
}
SKIP = {"uv.lock", "tests/test_no_personal_data.py"}  # third-party metadata; the patterns


def _tracked() -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT, capture_output=True, check=True,
        ).stdout  # fmt: skip
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [ROOT / p for p in out.decode().split("\0") if p and p not in SKIP]


def test_no_personal_details_in_tracked_files():
    hits = []
    for path in _tracked():
        if (
            path.suffix in {".png", ".jpg", ".webp", ".ico", ".glb", ".woff2", ".wasm"}
            or not path.is_file()
        ):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for name, pattern in PATTERNS.items():
            for m in pattern.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                hits.append(f"{path.relative_to(ROOT)}:{line}: {name}: {m.group(0)}")
    assert not hits, "\n".join(hits)
