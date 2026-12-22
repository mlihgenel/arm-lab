"""Fetch a trained model, and what its recordings say about running it, at fixed commits."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from armlab import dataset_revision, hfjobs, policymodels, trainruns
from armlab.jobs import import_hub, now

SPARE = 200 * 1024**2  # bytes that must stay free


def _fetch(ctx, stage: Path, repo: str, sha: str, kind: str, wanted: dict) -> None:
    """Download ``wanted`` (name -> size, sha256 or None) and compare every file with it."""
    stage.mkdir(parents=True)
    sizes = {name: size for name, (size, _) in wanted.items()}
    import_hub._download(ctx, stage, repo, sha, sizes, repo_type=kind)
    shutil.rmtree(stage / ".cache", ignore_errors=True)
    ctx.progress(None, "verifying")
    for name, (size, digest) in wanted.items():
        path = stage / name
        whole = path.is_file() and path.stat().st_size == size
        if whole and digest:
            whole = dataset_revision._hash_file(path, lambda _: None) == digest
        if not whole:
            raise ValueError(f"{name} did not arrive whole. Try again.")


def run(params, ctx):
    run_id, repo, sha = params["id"], params["repo"], params["revision"]
    target = policymodels.folder(run_id)
    there = hfjobs.file_sizes(repo, sha, "model")
    needed = trainruns.loadable(repo, sha, frozenset(there))
    model = {name: there[name] for name in needed}
    all_data = hfjobs.file_sizes(params["dataset"], params["dataset_revision"], "dataset")
    data = {k: v for k, v in all_data.items() if k.startswith(("meta/", "data/"))}
    if "meta/info.json" not in data:
        raise ValueError("The recordings of this model are not on Hugging Face any more.")
    target.parent.mkdir(parents=True, exist_ok=True)
    size = sum(size for size, _ in (model | data).values())
    if shutil.disk_usage(target.parent).free < size + SPARE:
        raise ValueError(f"Not enough free space: the model needs {size / 1e6:.0f} MB.")

    stage = ctx.transfer_path  # the agent removes it, also after a cancelled job
    fresh = target.with_name(f"{target.name}.new")
    try:
        _fetch(ctx, stage / "data", params["dataset"], params["dataset_revision"], "dataset", data)
        _fetch(ctx, stage / "model", repo, sha, "model", model)
        config = json.loads((stage / "model/config.json").read_text(encoding="utf-8"))
        found = policymodels.facts(config, stage / "data")
        found |= {"repo": repo, "revision": sha, "files": sorted(model), "downloaded_at": now()}
        shutil.rmtree(fresh, ignore_errors=True)
        fresh.mkdir()
        shutil.move(stage / "model", fresh / "model")  # maybe from another disk
        ctx.begin_commit()
        shutil.rmtree(target, ignore_errors=True)
        os.replace(fresh, target)
        policymodels.write(run_id, found)
    finally:
        shutil.rmtree(fresh, ignore_errors=True)
        shutil.rmtree(stage, ignore_errors=True)
    return {"model": run_id}
