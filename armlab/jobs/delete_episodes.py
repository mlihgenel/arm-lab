"""Remove episodes from a closed dataset.

LeRobot writes the remaining episodes to a new folder; only when that passes the check is the
original moved to the trash and the new one given its name. Nothing is deleted.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from armlab.datasets_tools import validate
from armlab.hw import lerobot_compat
from armlab.recording import read_sidecar, trash_dataset, write_sidecar


def run(params: dict, ctx) -> dict:
    path = Path(params["path"])
    episodes = sorted(set(params["episodes"]))
    side = read_sidecar(path)
    if side.get("recording_status") not in ("complete", "repaired"):
        raise RuntimeError("the dataset was not completed: run `armlab dataset repair` first")
    ctx.progress(None, "checking")
    before = validate(path)
    if not before.ok:
        raise RuntimeError(f"the dataset failed its check: {before.problems[0]}")
    if not set(episodes) < set(range(before.episodes)):
        raise RuntimeError(
            f"episodes must be some of 0..{before.episodes - 1}, and at least one must remain"
        )
    target = path.parent / f".edit-{path.name}"
    shutil.rmtree(target, ignore_errors=True)  # left by a cancelled run
    try:
        ctx.progress(None, f"copying {before.episodes - len(episodes)} episodes")
        lerobot_compat.delete_episodes(path, f"local/{path.name}", episodes, target)

        kept = [i for i in range(before.episodes) if i not in episodes]
        old = {e["index"]: e for e in side.get("episodes") or []}
        side["episodes"] = [{**old[i], "index": new} for new, i in enumerate(kept) if i in old]
        side["episodes_saved"] = len(kept)
        side.pop("validation", None)
        for stale in ("hub", "transfers"):  # they describe the dataset before the edit
            side.pop(stale, None)
        edit = {"op": "delete_episodes", "episodes": episodes}
        side["edits"] = [*side.get("edits", []), edit]
        write_sidecar(target, side)

        ctx.progress(None, "checking the result")
        after = validate(target)
        if not after.ok:
            raise RuntimeError(f"the edited dataset failed its check: {after.problems[0]}")
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)  # a copy; the original is untouched
        raise
    begin_commit = getattr(ctx, "begin_commit", None)
    if begin_commit is not None:
        begin_commit()
    try:
        original = trash_dataset(path.parent, path.name)
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)  # the original did not move; drop the copy
        raise
    try:
        target.rename(path)
    except OSError:
        original.rename(path)
        shutil.rmtree(target, ignore_errors=True)
        raise
    ctx.log(json.dumps({"original": str(original)}))
    return {"episodes": len(kept), "original": original.name}
