"""Local staging owned by one import, including after runner death."""

import re
import shutil
from pathlib import Path


def location(root: Path, job_id: str) -> Path:
    if not isinstance(job_id, str) or not re.fullmatch("[0-9a-f]{12}", job_id):
        raise ValueError("invalid import id")
    return root / f".import-{job_id}"


def pending(record: dict, configured) -> Path | None:
    if record.get("kind") not in ("import_folder", "import_hub"):
        return None
    root = configured()
    params = record.get("params")
    if not root or not isinstance(params, dict):
        return None
    try:
        root = Path(root).expanduser().resolve()
        if str(root) != params.get("write_root"):
            return None
        stage = location(root, record["id"])
        return stage if stage.is_dir() else None
    except (OSError, ValueError, RuntimeError):
        return None


def remove(stage: Path, root: Path, job_id: str) -> None:
    if stage != location(root, job_id) or not stage.is_dir() or stage.is_symlink():
        return
    if stage.resolve(strict=True) != stage or stage.parent != root.resolve(strict=True):
        return
    shutil.rmtree(stage)
