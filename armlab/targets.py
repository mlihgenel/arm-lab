"""Send a dataset to another computer over SSH (``targets.yaml``).

This is the robot computer pushing to, say, a GPU machine (``remotes.yaml`` is the other
direction: your computer connecting to the robot). It uses your SSH configuration and keys, with
no password prompts; rsync when both sides have it (it resumes), otherwise tar over ssh.
"""

from __future__ import annotations

import binascii
import io
import re
import shlex
import shutil
import subprocess
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, field_validator

from armlab import oscompat, paths
from armlab.config import _Strict
from armlab.dataset_revision import cached_manifest, content_digest, transfer_history
from armlab.datasets_tools import TRASH
from armlab.hub import ready_dataset, save_transfer_sidecar
from armlab.jobs import lock_dataset
from armlab.transfer_files import (
    SAFE_REMOTE_NAME,
    SIDECARS,
    _sidecar_bytes,
    require_approval,
    stage_dataset,
    transfer_plan,
)

# Unknown or changed host keys are refused even if ~/.ssh/config relaxes it: the transfer can
# delete files at the destination, so it must reach the machine the operator approved.
SSH_OPTIONS = [
    "-o",
    "BatchMode=yes",
    "-o",
    "ConnectTimeout=10",
    "-o",
    "StrictHostKeyChecking=yes",
]
SKIP = ("images", TRASH)  # temporary frames and the repair trash stay here
CHECK_TIMEOUT_S = 30
FINGERPRINT_TIMEOUT_S = 900  # cksum reads every file that would be removed, videos included
MANIFEST = ".armlab-manifest"  # last member of the archive: what a complete transfer contains


class Target(_Strict):
    ssh: str  # an ~/.ssh/config alias or user@host
    datasets_dir: str = Field(default="armlab-datasets")  # relative paths: from the remote home
    activate: str | None = None  # shell line that puts LeRobot on the PATH there

    @field_validator("ssh")
    @classmethod
    def _host(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]*", value):
            raise ValueError("ssh: a host alias or user@host")
        return value

    @field_validator("datasets_dir")
    @classmethod
    def _folder(cls, value: str) -> str:
        if not re.fullmatch(r"(~/)?[A-Za-z0-9_./-]+", value) or value.startswith("-"):
            raise ValueError("datasets_dir: letters, digits, _ . / - and a leading ~/ only")
        return value.rstrip("/") or "/"


def targets_file() -> Path:
    return paths.config_dir() / "targets.yaml"


def load_targets() -> dict[str, Target]:
    try:
        data = yaml.safe_load(targets_file().read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return {}
    except yaml.YAMLError as exc:
        raise ValueError("targets.yaml contains invalid YAML") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{targets_file()}: expected names with their settings")
    return {str(name): Target.model_validate(value) for name, value in data.items()}


def target(name: str) -> Target:
    targets = load_targets()
    if name not in targets:
        known = ", ".join(targets) or "none"
        raise ValueError(f"no target named {name!r} in {targets_file()} (known: {known})")
    return targets[name]


def _ssh(t: Target, command: str, timeout: float = CHECK_TIMEOUT_S) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["ssh", *SSH_OPTIONS, "--", t.ssh, command],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"no answer from {t.ssh} within {timeout:.0f} s") from None


def _remote_path(path: str) -> str:
    return "~/" + shlex.quote(path[2:]) if path.startswith("~/") else shlex.quote(path)


def check(t: Target) -> list[tuple[str, bool, str]]:
    """``(what, ok, detail)`` for each thing a transfer (and later training) needs."""
    results: list[tuple[str, bool, str]] = []

    def remote(what: str, command: str) -> bool:
        try:
            done = _ssh(t, command)
        except (OSError, RuntimeError) as exc:
            results.append((what, False, str(exc)))
            return False
        text = (done.stdout.strip() or done.stderr.strip()).splitlines()
        results.append((what, done.returncode == 0, text[-1] if text else ""))
        return done.returncode == 0

    if not remote("login without a password", "true"):
        return results
    folder = _remote_path(t.datasets_dir)
    remote("writable folder", f"mkdir -p {folder} && test -w {folder}")
    remote("free space", f"df -Ph {folder} | tail -n 1")
    remote("rsync (optional; tar otherwise)", "command -v rsync")
    activate = f"{t.activate} && " if t.activate else ""
    remote(
        "LeRobot (for training)", f"{activate}python -c 'import lerobot;print(lerobot.__version__)'"
    )
    remote("NVIDIA GPU (for training)", "nvidia-smi --query-gpu=name --format=csv,noheader")
    return results


def remote_files(t: Target, folder: str) -> dict[str, int]:
    roots = " -o ".join(f"-path {shlex.quote('./' + name)}" for name in SKIP)
    command = (
        f"cd {_remote_path(folder)} && find . \\( {roots} \\) -prune -o -type f -exec wc -c {{}} +"
    )
    done = _ssh(t, command)
    if done.returncode != 0:
        raise RuntimeError(f"cannot list the copy: {done.stderr.strip()}")
    files = {}
    for line in done.stdout.splitlines():
        size, _, name = line.strip().partition(" ")
        if name.startswith("./"):  # not the "total" lines
            files[name[2:]] = int(size)
    return files


def remote_fingerprints(t: Target, folder: str, names: list[str]) -> dict[str, str]:
    """POSIX ``cksum`` (CRC and size) of files that would be removed, so an approval stops
    matching when one of them changes content with the same size."""
    if not names:
        return {}
    quoted = " ".join(shlex.quote(name) for name in names)
    done = _ssh(t, f"cd {_remote_path(folder)} && cksum -- {quoted}", timeout=FINGERPRINT_TIMEOUT_S)
    if done.returncode != 0:
        raise RuntimeError(f"cannot read the files to be removed: {done.stderr.strip()}")
    result = {}
    for line in done.stdout.splitlines():
        crc, _, rest = line.strip().partition(" ")
        size, _, name = rest.partition(" ")
        result[name] = f"{crc}:{size}"
    return result


def remote_digests(t: Target, folder: str, names: list[str]) -> tuple[dict[str, str], str]:
    if not names:
        return {}, "sha256"
    if any(not SAFE_REMOTE_NAME.fullmatch(n) or set(n.split("/")) & {".", ".."} for n in names):
        raise ValueError("unsafe remote file name")
    quoted = " ".join(shlex.quote("./" + n) for n in names)
    command = (
        f"cd {_remote_path(folder)} || exit 1; set -- {quoted}; "
        'if command -v sha256sum >/dev/null; then echo sha256; sha256sum "$@"; '
        'elif command -v shasum >/dev/null; then echo sha256; shasum -a 256 "$@"; '
        'else echo cksum; cksum "$@"; fi'
    )
    done = _ssh(t, command, timeout=FINGERPRINT_TIMEOUT_S)
    method, _, output = done.stdout.partition("\n")
    if done.returncode or method not in ("sha256", "cksum"):
        raise RuntimeError("cannot read remote content hashes")
    result = {}
    for line in output.splitlines():
        fields = line.split()
        if len(fields) != (3 if method == "cksum" else 2):
            raise RuntimeError("invalid remote content hash")
        result[fields[-1].removeprefix("*").removeprefix("./")] = fields[0]
    if result.keys() != set(names):
        raise RuntimeError("incomplete remote content hashes")
    return result, method


# POSIX cksum uses the opposite bit order from crc32 and appends the byte count.
_REVERSE = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def _cksum(path: Path, name: str) -> str:
    source = path / name
    crc = 0xFFFFFFFF
    size = 0
    stream = io.BytesIO(_sidecar_bytes(source)) if name in SIDECARS else source.open("rb")
    with stream:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            crc = binascii.crc32(chunk.translate(_REVERSE), crc)
    length = size.to_bytes((size.bit_length() + 7) // 8, "little")
    crc = binascii.crc32(length.translate(_REVERSE), crc)
    return str(int(f"{crc:032b}"[::-1], 2))


def _compare(t, folder, path, entries, names):
    hashes, method = remote_digests(t, folder, names)
    expected = {e["path"]: e["sha256"] for e in entries}
    changed = [
        n for n in names if hashes[n] != (_cksum(path, n) if method == "cksum" else expected[n])
    ]
    return changed, hashes, method


def _protected_guard() -> str:
    """Shell: the local-only folders may exist at the destination only as real folders.

    The preview and the install use this same rule, so a change in between is caught by the
    install instead of being followed or deleted."""
    checks = "".join(
        f'p="$dest"/{shlex.quote(name)}; '
        'if [ -e "$p" ] || [ -L "$p" ]; then '
        'if [ ! -d "$p" ] || [ -L "$p" ]; then '
        'echo "$p is not a plain folder; move it away and send again" >&2; exit 1; fi; fi; '
        for name in SKIP
    )
    return checks


def _prune_protected() -> str:
    roots = " -o ".join(f'-path "$dest"/{shlex.quote(name)}' for name in SKIP)
    return f"\\( {roots} \\) -prune -o"


def _tar_command(
    t: Target,
    folder: str,
    remove: tuple[str, ...] = (),
    fingerprints: dict[str, str] | None = None,
) -> list[str]:
    dest = _remote_path(folder)
    fingerprints = fingerprints or {}
    if any(name not in fingerprints for name in remove):
        raise ValueError("every file to be removed needs the fingerprint that was approved")
    # "crc size ./name": exactly what `cksum` prints, so the install can compare the file as it is
    # now with the one the operator approved, not only its name.
    approved = shlex.quote(
        "\n".join(f"{fingerprints[name].replace(':', ' ')} ./{name}" for name in remove)
    )
    roots = " -o ".join(f"-path {shlex.quote('./' + name)}" for name in SKIP)
    keep = " ".join(shlex.quote(name) for name in SKIP)
    # The destination is replaced in one rename. Local-only folders (temporary frames, the
    # repair trash) are never sent and never removed: they move from the old copy into the new
    # one BEFORE it goes live. Any failure or signal before that point puts everything back
    # (`undo`), and a failure exits non-zero so the transfer is not recorded as done.
    script = (
        f"set -e; dest={dest}; moved=; installed=; "
        'stage=$(mktemp -d "${dest}.incoming.XXXXXXXX"); '
        "undo() { "
        'if [ -z "$installed" ]; then '
        'for n in $moved; do mv "$stage/new/$n" "$stage/old/$n" || true; done; '
        'if [ -e "$stage/old" ] || [ -L "$stage/old" ]; then '
        'if [ ! -e "$dest" ] && [ ! -L "$dest" ]; then '
        'mv "$stage/old" "$dest" || { echo "previous copy kept in $stage/old" >&2; '
        "return 1; }; fi; fi; fi; "
        # once the new copy is live a failed cleanup must not turn the transfer into a failure
        'rm -rf "$stage" || [ -n "$installed" ]; }; '
        "trap 'undo || exit 1' EXIT; "
        "trap 'exit 1' HUP INT TERM; "
        'mkdir "$stage/new"; tar -xf - -C "$stage/new"; '
        f"{_complete_archive()}"
        'if [ -e "$dest" ] || [ -L "$dest" ]; then '
        '{ [ -d "$dest" ] && [ ! -L "$dest" ]; } || '
        '{ echo "Destination is not a plain folder" >&2; exit 1; }; '
        f"{_protected_guard()}"
        'stage_root=$(cd "$stage/new" && pwd); '
        f'(cd "$dest"; find . \\( {roots} \\) -prune -o ! -type d -exec sh -c '
        """'root=$1; allowed=$2; shift 2; nl=$(printf "\\nx"); nl=${nl%x}; """
        """for f do case $f in *"$nl"*) echo "A destination file name has a line break" >&2; """
        """exit 1;; esac; """
        """[ -f "$f" ] && [ ! -L "$f" ] """
        """&& { [ -f "$root/$f" ] || { now=$(cksum -- "$f") """
        """&& printf "%s\\n" "$allowed" | grep -Fxq -e "$now"; }; } """
        """|| { echo "Destination contains extra files, or one changed after approval: $f" >&2; """
        """exit 1; }; """
        f"""done' sh "$stage_root" {approved} {{}} +); """
        'mv "$dest" "$stage/old"; '
        f"for n in {keep}; do "
        # Note the folder BEFORE moving it: a signal between the move and the note would
        # otherwise leave `undo` unaware of it, and cleaning up would delete the folder.
        'if [ -d "$stage/old/$n" ]; then '
        'moved="$moved $n"; mv "$stage/old/$n" "$stage/new/$n"; fi; '
        "done; fi; "
        'mv "$stage/new" "$dest"; installed=1'
    )
    return ["ssh", *SSH_OPTIONS, "--", t.ssh, script]


def _complete_archive() -> str:
    """Shell: refuse an archive that ended early.

    ``tar`` treats a stream cut between two members as finished, so the sender ends with a list
    of every file and its size and the install checks it before anything is replaced."""
    return (
        f'[ -f "$stage/new/{MANIFEST}" ] || '
        '{ echo "The transfer ended early (no file list)" >&2; exit 1; }; '
        "while IFS=' ' read -r size name; do "
        '[ -n "$name" ] && [ -f "$stage/new/$name" ] && [ ! -L "$stage/new/$name" ] || '
        '{ echo "The transfer ended early: $name is missing" >&2; exit 1; }; '
        'set -- $(wc -c < "$stage/new/$name"); '
        '[ "$1" = "$size" ] || '
        '{ echo "The transfer ended early: $name has $1 of $size bytes" >&2; exit 1; }; '
        f'done < "$stage/new/{MANIFEST}"; rm -f "$stage/new/{MANIFEST}"; '
    )


def _copy_with_tar(
    t: Target,
    path: Path,
    folder: str,
    files: dict[str, int],
    ctx,
    remove: tuple[str, ...] = (),
    fingerprints: dict[str, str] | None = None,
) -> None:
    total, sent = max(1, sum(files.values())), 0
    with ctx.child(_tar_command(t, folder, remove, fingerprints), stdin=subprocess.PIPE) as proc:
        assert proc.stdin is not None
        with tarfile.open(fileobj=proc.stdin, mode="w|") as archive:
            for name, size in files.items():
                archive.add(path / name, arcname=name, recursive=False)
                sent += size
                ctx.progress(sent / total, "copying")
            listing = "".join(f"{size} {name}\n" for name, size in files.items()).encode()
            info = tarfile.TarInfo(MANIFEST)
            info.size = len(listing)
            archive.addfile(info, io.BytesIO(listing))
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("tar over ssh failed (see the log)")


def _rsync_command(t: Target, path: Path, folder: str) -> list[str]:
    command = ["rsync", "-a", "--checksum", "--partial", "-e", shlex.join(["ssh", *SSH_OPTIONS])]
    for name in SKIP:
        command += ["--exclude", f"/{name}/"]
    return [*command, f"{path}/", f"{t.ssh}:{_remote_path(folder + '/')}"]


def _destination(path: Path, name: str) -> tuple[Target, str]:
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", path.name):
        raise ValueError(f"unsafe dataset name for SSH: {path.name!r}")
    t = target(name)
    return t, f"{t.datasets_dir.rstrip('/')}/{path.name}"


def _inspect(t: Target, folder: str, path: Path, entries) -> tuple[str, dict, dict[str, str]]:
    files = {e["path"]: e["bytes"] for e in entries}
    probe = _ssh(
        t,
        f"dest={_remote_path(folder)}"
        ' && if [ -L "$dest" ] || { [ -e "$dest" ] && [ ! -d "$dest" ]; }; then '
        'echo "$dest is not a plain folder" >&2; exit 1; fi'
        " && (command -v rsync >/dev/null && echo rsync || echo tar)"
        ' && if [ -d "$dest" ]; then '
        f"{_protected_guard()}"
        f'links=$(find "$dest" {_prune_protected()} -type l -print | head -n 1); '
        'if [ -n "$links" ]; then echo "destination contains a symbolic link: $links" >&2; '
        "exit 1; fi; echo existing; fi",
    )
    if probe.returncode != 0:
        raise RuntimeError(f"cannot inspect destination {t.ssh}: {probe.stderr.strip()}")
    mode, _, flags = probe.stdout.strip().partition("\n")
    if mode not in ("rsync", "tar") or flags not in ("", "existing"):
        raise RuntimeError("invalid transfer response from destination")
    existing = remote_files(t, folder) if flags == "existing" else {}
    doomed = sorted(existing.keys() - files.keys())
    fingerprints = remote_fingerprints(t, folder, doomed)
    same = sorted(n for n in files if existing.get(n) == files[n])
    changed, hashes, method = _compare(t, folder, path, entries, same)
    plan = transfer_plan(
        f"{t.ssh}:{folder}",
        files,
        existing,
        revision=content_digest(entries),
        fingerprints={**fingerprints, **hashes, ":method": method},
    )
    plan["changed_same_size"] = changed
    return mode, plan, fingerprints


def preview(params: dict) -> dict:
    path = Path(params["path"])
    t, folder = _destination(path, params["target"])
    with lock_dataset(path):
        entries = cached_manifest(path)
        ready_dataset(path)
        return _inspect(t, folder, path, entries)[1]


def _withdraw_verification(ctx, path: Path, name: str) -> None:
    """The copy on ``name`` is no longer the one recorded: say so until the new one is verified."""

    def stale(entry) -> bool:
        return entry.get("target") == name and entry.get("verified") is True

    if any(stale(x) for x in transfer_history(path).get("transfers") or []):
        save_transfer_sidecar(
            ctx,
            path,
            lambda side: side.update(
                transfers=[{**x, "verified": False} if stale(x) else x for x in side["transfers"]]
            ),
        )


def send(path: Path, name: str, ctx, approval: str | None = None) -> dict[str, Any]:
    """Copy a completed, checked dataset to the target ``name`` and verify the copy."""
    t, folder = _destination(path, name)
    ctx.progress(None, "checking")
    with stage_dataset(path, getattr(ctx, "transfer_path", None)) as (staged, files):
        ready_dataset(staged)
        entries = cached_manifest(path, staged=staged)
        mode, plan, fingerprints = _inspect(t, folder, staged, entries)
        require_approval(plan, approval)
        created = _ssh(t, f"mkdir -p {_remote_path(t.datasets_dir)}")
        if created.returncode:
            raise RuntimeError(f"cannot create destination folder: {created.stderr.strip()}")
        ctx.progress(None, "copying")
        if plan["remove"]:
            # A staged replacement checks the deletion list just before installing the copy.
            _copy_with_tar(t, staged, folder, files, ctx, tuple(plan["remove"]), fingerprints)
        elif not oscompat.WINDOWS and mode == "rsync" and shutil.which("rsync"):
            _withdraw_verification(ctx, path, name)  # rsync writes into the live folder
            if ctx.run(_rsync_command(t, staged, folder)) != 0:
                raise RuntimeError("rsync failed (see the log)")
        else:
            _copy_with_tar(t, staged, folder, files, ctx)
        _withdraw_verification(ctx, path, name)  # the copy verified before is replaced
        ctx.progress(None, "verifying")
        copied = remote_files(t, folder)
        wrong = [f for f, size in files.items() if copied.get(f) != size]
        extra = sorted(copied.keys() - files.keys())
        problems = []
        if wrong:
            problems.append(f"{len(wrong)} file(s) did not arrive whole, e.g. {wrong[0]}")
        if extra:
            problems.append(f"{len(extra)} unexpected remote file(s), e.g. {extra[0]}")
        if problems:
            raise RuntimeError(". ".join(problems))
        changed, _, method = _compare(t, folder, staged, entries, sorted(files))
        if changed:
            raise RuntimeError(f"remote content mismatch: {changed[0]}")
        if method == "cksum":
            ctx.log("warning: weak verification (POSIX cksum only)")
    where = f"{t.ssh}:{folder}"
    entry = {"target": name, "where": where, "at": datetime.now().isoformat(timespec="seconds")}
    entry.update(
        digest=content_digest(entries), verified=True, method=method, weak=method == "cksum"
    )
    save_transfer_sidecar(
        ctx,
        path,
        lambda side: side.update(
            transfers=[*[x for x in side.get("transfers", []) if x.get("target") != name], entry]
        ),
    )
    return {"target": name, "where": where, "files": len(files)}


def run(params: dict, ctx) -> dict:
    """The ``ssh_send`` job."""
    return send(Path(params["path"]), params["target"], ctx, params.get("approval"))
