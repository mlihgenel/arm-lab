"""Inspect one dataset revision and download only its supported LeRobot files."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from armlab import dataset_import as imp
from armlab import dataset_revision as revision
from armlab import hub, oscompat, recording
from armlab.transfer_files import SIDECARS

IDLE_SECONDS = 120


def parse(repo_id, ref=None):
    if repo_id.startswith(hub.DATASET_URL_PREFIX):
        repo_id, _, branch = (
            repo_id.removeprefix(hub.DATASET_URL_PREFIX).rstrip("/").partition("/tree/")
        )
        if branch and ref and branch != ref:
            raise ValueError("Choose one revision.")
        ref = branch or ref
    if not hub.REPO_ID.fullmatch(repo_id) or ".." in repo_id:
        raise ValueError("Enter a Hugging Face dataset as user/name.")
    if ref and (not re.fullmatch(r"[a-zA-Z0-9_.-][a-zA-Z0-9_./-]{0,199}", ref) or ".." in ref):
        raise ValueError("Invalid revision.")
    return imp.Source("hub", repo_id=repo_id, revision=ref or None)


class MetadataError(ValueError):
    """A safe message for the operator."""


def _request(call):
    try:
        return hub._within(call)
    except MetadataError:
        raise
    except TimeoutError:
        raise ValueError("Hugging Face timed out. Try again.") from None
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status == 403:
            raise ValueError("Accept its terms on Hugging Face or sign in.") from None
        if status in (401, 404):
            raise ValueError("Sign in or check the dataset name and revision.") from None
        raise ValueError("Could not read this Hugging Face dataset.") from None


def review(source, root):
    from huggingface_hub import HfApi, hf_hub_download

    source = parse(source.repo_id, source.revision)
    repo = source.repo_id
    api = HfApi()
    metadata = _request(
        lambda: api.dataset_info(repo, revision=source.revision, files_metadata=True)
    )
    sha = revision.commit_id(metadata.sha)
    if not sha or (revision.commit_id(source.revision) and source.revision != sha):
        raise ValueError("Cannot confirm the dataset revision.")
    files = {f.rfilename: f.size for f in metadata.siblings or []}
    sizes = {k: v for k, v in files.items() if imp._known(k)}
    if "meta/info.json" not in sizes or not all(type(n) is int and n >= 0 for n in sizes.values()):
        raise ValueError("Choose a LeRobot dataset with known file sizes.")

    def metadata_files():
        with tempfile.TemporaryDirectory() as temp:
            result = {}
            for name in ("meta/info.json", "meta/tasks.parquet", "meta/armlab.json"):
                if name in sizes:
                    if sizes[name] > 16 * 1024**2:
                        raise MetadataError("Metadata too large")
                    result[name] = Path(
                        hf_hub_download(
                            repo_id=repo,
                            repo_type="dataset",
                            filename=name,
                            revision=sha,
                            local_dir=temp,
                        )
                    )
            return result["meta/info.json"].read_bytes(), imp._tasks(
                result["meta/info.json"].parent.parent
            )

    raw, tasks = _request(metadata_files)
    approval = imp._digest([repo, sha, sizes])
    plan = imp._plan(
        root, repo.split("/")[1], imp._info(raw), sizes, len(files) - len(sizes), approval, tasks
    )
    license_ = (metadata.card_data or {}).get("license")
    plan.update(
        revision=sha,
        private=bool(metadata.private),
        license=license_ if isinstance(license_, str) else None,
    )
    extra = {
        name
        for name in files.keys() - sizes.keys()
        if name.startswith(("meta/", "data/", "videos/"))
    }
    if extra:
        plan["warnings"].append("Upload it to your account to train.")
    return plan, sizes, extra


def snapshot(stage, repo, sha, names, repo_type="dataset"):
    from huggingface_hub import snapshot_download

    snapshot_download(
        repo_id=repo, repo_type=repo_type, revision=sha, local_dir=stage, allow_patterns=names
    )


def _download(ctx, stage, repo, sha, sizes, repo_type="dataset"):
    # Use a stoppable process. A timed-out thread could keep writing into a removed folder.
    command = [*oscompat.module_command("armlab.jobs.import_hub")]
    # Xet can cache chunks outside the monitored directory before assembling a file.
    env = dict(os.environ, HF_HUB_DISABLE_XET="1")
    with ctx.child(command, stdin=subprocess.PIPE, env=env) as child:
        try:
            child.stdin.write(json.dumps([str(stage), repo, sha, list(sizes), repo_type]).encode())
            child.stdin.close()
            last = time.monotonic()
            previous = 0
            while child.poll() is None:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    child.wait(timeout=1)
                    break
                current = 0
                for path in stage.rglob("*"):
                    with contextlib.suppress(FileNotFoundError):
                        if path.is_file():
                            current += path.stat().st_size
                if current != previous:
                    previous = current
                    last = time.monotonic()
                if time.monotonic() - last > IDLE_SECONDS:
                    raise ValueError("Hugging Face download timed out.")
                ctx.progress(min(1, current / sum(sizes.values())), "downloading")
            if child.returncode:
                raise ValueError("Hugging Face download failed.")
        except BaseException:
            if child.poll() is None:
                child.kill()
                child.wait()
            raise


def _verify(stage, repo, sha, sizes, extra):
    from huggingface_hub import HfApi

    cache = stage / ".cache"
    if cache.is_dir() and not cache.is_symlink() and cache.resolve() == cache:
        shutil.rmtree(cache)
    inventory, skipped = imp._inventory(stage)
    if skipped or inventory.keys() != sizes.keys():
        raise ValueError("Downloaded files differ from the preview.")
    entries = []
    for name, size in sizes.items():
        path = stage / name
        if path.resolve() != path or path.stat().st_size != size:
            raise ValueError("Downloaded file differs from the preview.")
        entries.append(
            dict(path=name, bytes=size, sha256=revision._hash_file(path, lambda _: None))
        )
    problems = _request(lambda: hub.verify_remote(HfApi(), repo, sha, entries))
    if set(problems) != extra:
        raise ValueError("Hub verification failed.")
    return not extra


def record_verified(stage, target, params, plan):
    cache = revision.HashCache.load()
    entries = revision.manifest(stage)
    for entry in entries:
        name = entry["path"]
        if name not in SIDECARS:
            stat = (stage / name).stat()
            cache.store(target / name, stat.st_size, stat.st_mtime_ns, entry["sha256"])
    side = recording.read_sidecar(stage)
    side["hub"] = dict(
        repo_id=params["repo_id"],
        revision=plan["revision"],
        head=plan["revision"],
        verified=True,
        private=plan["private"],
        files=len(entries),
        digest=revision.content_digest(entries),
        url=hub.DATASET_URL_PREFIX + params["repo_id"],
    )
    recording.write_sidecar(stage, side)
    cache.save()


def run(params, ctx):
    repo = params["repo_id"]
    sha = params["revision"]
    if not revision.commit_id(sha):
        raise ValueError("Review a fixed dataset revision first.")
    plan, sizes, extra = review(parse(repo, sha), Path(params["write_root"]))

    def download(stage):
        ctx.progress(0, "downloading")
        _download(ctx, stage, repo, sha, sizes)
        ctx.progress(None, "verifying")
        if extra:
            ctx.log("Upload it to your account to train.")
        return _verify(stage, repo, sha, sizes, extra)

    return imp._publish(params, ctx, plan, download)


if __name__ == "__main__":
    folder, repo_id, commit, names, kind = json.load(sys.stdin)
    snapshot(Path(folder), repo_id, commit, names, kind)
