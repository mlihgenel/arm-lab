"""Warnings about motion are advisory, and copies require equal frame data."""

import json

import numpy as np
import pytest

from armlab.datasets_tools import validate
from armlab.recording import list_datasets, write_sidecar

pq = pytest.importorskip("pyarrow.parquet")
pa = pytest.importorskip("pyarrow")
NAMES = ["shoulder_pan.pos", "elbow_flex.pos", "gripper.pos"]


def write_dataset(path, actions, states=None, *, stats=True, names=NAMES):
    states = actions if states is None else states
    features = {
        key: {"names": names, "dtype": "float32"} for key in ("action", "observation.state")
    }
    data = path / "data/chunk-000/file-000.parquet"
    meta = path / "meta/episodes/chunk-000/file-000.parquet"
    data.parent.mkdir(parents=True, exist_ok=True)
    meta.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    frames = []
    for i, (action, state) in enumerate(zip(actions, states, strict=True)):
        row = {
            "episode_index": i,
            "length": len(action),
            "data/chunk_index": 0,
            "data/file_index": 0,
        }
        for key, values in (("action", action), ("observation.state", state)):
            if stats:
                for stat, fn in (("min", np.min), ("max", np.max)):
                    row[f"stats/{key}/{stat}"] = fn(values, axis=0).tolist()
        rows.append(row)
        frames.extend(
            {"episode_index": i, "frame_index": j, "action": a, "observation.state": s}
            for j, (a, s) in enumerate(zip(action, state, strict=True))
        )
    pq.write_table(pa.Table.from_pylist(rows), meta)
    pq.write_table(pa.Table.from_pylist(frames), data)
    (path / "meta/info.json").write_text(
        json.dumps(
            {
                "features": features,
                "total_frames": len(frames),
                "total_episodes": len(rows),
                "fps": 30,
                "data_path": "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet",
            }
        )
    )
    write_sidecar(path, {"recording_status": "complete", "episodes_saved": len(rows)})


@pytest.mark.parametrize("stats", [True, False])
def test_motion_warnings_and_single_still_joint(tmp_path, stats):
    from armlab.episodechecks import read, warnings

    write_dataset(
        tmp_path,
        [
            [[0, 0, 0], [1, 1, 1.1]],
            [[0, 0, 0], [2, 2, 1]],
            [[0, 0, 0], [2, 1, 2]],
        ],
        stats=stats,
    )
    found = read(tmp_path)
    assert found[2].still_joints == ["elbow_flex.pos"]
    assert warnings(found) == [
        "Episode 1: the arm never moved",
        "Episode 2: the gripper never moved",
    ]


def test_all_grippers_still_and_arm_did_not_follow(tmp_path):
    from armlab.episodechecks import read, warnings

    write_dataset(
        tmp_path,
        [[[0, 0, 0], [2, 2, 0]], [[0, 0, 0], [3, 3, 0]]],
        [[[0, 0, 0], [0, 0, 0]], [[0, 0, 0], [3, 3, 0]]],
    )
    result = warnings(read(tmp_path))
    assert "Episode 1: the arm did not follow" in result
    assert "The gripper never moved in any episode" in result
    assert len(result) == 2


def test_duplicates_require_identical_actions_and_states(tmp_path):
    from armlab.episodechecks import read, warnings

    first = [[0, 0, 0], [2, 3, 4], [3, 4, 5]]
    other = [first[2], first[1], first[0]]
    write_dataset(tmp_path, [first, other, first, first], [first, other, other, first])
    found = read(tmp_path)
    assert [e.duplicate_of for e in found] == [None, None, None, 0]
    assert warnings(found) == ["Episode 4 is a copy of episode 1"]


def test_foreign_names_without_gripper(tmp_path):
    from armlab.episodechecks import read, warnings

    write_dataset(tmp_path, [[[0, 0, 0], [2, 2, 0]]], names=["a", "b", "c"])
    assert warnings(read(tmp_path)) == []


def test_fingerprint_is_order_and_shape_sensitive():
    from armlab.episodechecks import fingerprint

    a = np.array([[1, 2], [3, 4]], dtype=">f4")
    assert fingerprint(a, a) == fingerprint(a.astype("<f8"), a.astype("<f8"))
    assert fingerprint(a, a) != fingerprint(a, a[::-1])
    assert fingerprint(a, a) != fingerprint(a.reshape(1, 4), a)


def test_missing_or_corrupt_metadata_is_advisory(tmp_path, caplog):
    from armlab.episodechecks import read

    assert read(tmp_path) == []
    (tmp_path / "meta").mkdir()
    (tmp_path / "meta/info.json").write_text("{")
    assert read(tmp_path) == []
    assert len(caplog.records) == 2


def test_validation_saves_advisory_warnings_and_list_reads_them(tmp_path):
    path = tmp_path / "demo"
    write_dataset(path, [[[0, 0, 0], [2, 2, 0]]])
    assert list_datasets(tmp_path, [])[0]["warnings"] == []
    before = (path / "meta/armlab.json").read_bytes()
    report = validate(path, save=False)
    assert report.ok and not report.problems
    assert report.warnings == ["The gripper never moved in any episode"]
    assert (path / "meta/armlab.json").read_bytes() == before
    validate(path)
    row = list_datasets(tmp_path, [])[0]
    assert row["warnings"] == report.warnings
    assert row["recording_status"] == "complete"


def test_falls_back_to_data_without_episode_statistics(tmp_path):
    from armlab.episodechecks import read, warnings

    write_dataset(tmp_path, [[[0, 0, 0], [3, 3, 0]]], stats=False)
    next(tmp_path.glob("meta/episodes/*/*.parquet")).unlink()
    assert warnings(read(tmp_path)) == ["The gripper never moved in any episode"]


def test_repair_refreshes_stale_warnings(tmp_path, monkeypatch):
    from armlab import datasets_tools
    from armlab.cli import main
    from armlab.jobs import busy_dataset
    from armlab.recording import read_sidecar

    write_dataset(tmp_path, [[[0, 0, 0], [3, 3, 0]]])
    write_sidecar(
        tmp_path,
        {
            "recording_status": "in_progress",
            "episodes_saved": 1,
            "validation": {"ok": True, "warnings": ["stale"]},
        },
    )
    checked = []

    def check(path):
        assert busy_dataset(path.name)
        checked.append(path)
        return validate(path)

    monkeypatch.setattr(datasets_tools, "validate", check)
    cmd = ["dataset", "repair", str(tmp_path), "--device", "mock"]
    assert main([*cmd, "--dry-run"]) == 0
    assert checked == []
    assert read_sidecar(tmp_path)["validation"]["warnings"] == ["stale"]
    assert main(cmd) == 0
    assert checked == [tmp_path]
    assert main(cmd) == 0
    assert checked == [tmp_path]
    assert read_sidecar(tmp_path)["validation"]["warnings"] == [
        "The gripper never moved in any episode"
    ]


def test_repair_is_usable_even_if_validation_would_fail(tmp_path, monkeypatch):
    from armlab import datasets_tools
    from armlab.recording import read_sidecar

    write_dataset(tmp_path, [[[0, 0, 0], [3, 3, 0]]])
    write_sidecar(tmp_path, {"recording_status": "in_progress", "episodes_saved": 1})

    def failed_check(path):
        raise OSError("cannot check the repaired dataset")

    monkeypatch.setattr(datasets_tools, "validate", failed_check)
    report = datasets_tools.repair(tmp_path)
    assert report.status == "repaired" and report.usable
    assert read_sidecar(tmp_path)["recording_status"] == "repaired"


def test_cli_repair_remains_successful_if_validation_fails(tmp_path, monkeypatch, capsys):
    from armlab import datasets_tools
    from armlab.cli import main
    from armlab.jobs import busy_dataset
    from armlab.recording import read_sidecar

    write_dataset(tmp_path, [[[0, 0, 0], [3, 3, 0]]])
    write_sidecar(tmp_path, {"recording_status": "in_progress", "episodes_saved": 1})

    def failed_check(path):
        assert busy_dataset(path.name)
        raise OSError("cannot check the repaired dataset")

    monkeypatch.setattr(datasets_tools, "validate", failed_check)
    assert main(["dataset", "repair", str(tmp_path), "--device", "mock"]) == 0
    assert "note: Validation could not finish (OSError)" in capsys.readouterr().out
    assert read_sidecar(tmp_path)["recording_status"] == "repaired"


def test_edit_rechecks_warnings_after_episode_removal(tmp_path, monkeypatch):
    from armlab.hw import lerobot_compat
    from armlab.jobs import delete_episodes
    from armlab.recording import read_sidecar

    path = tmp_path / "demo"
    moving = [[0, 0, 0], [3, 3, 3]]
    still_gripper = [[0, 0, 0], [3, 3, 0]]
    write_dataset(path, [still_gripper, moving])
    assert validate(path).warnings == ["Episode 1: the gripper never moved"]

    class Context:
        def progress(self, *args):
            pass

        def log(self, *args):
            pass

    def copy_kept(path, repo_id, episodes, target):
        assert episodes == [0]
        write_dataset(target, [moving])

    monkeypatch.setattr(lerobot_compat, "delete_episodes", copy_kept)
    assert delete_episodes.run({"path": str(path), "episodes": [0]}, Context())["episodes"] == 1
    assert read_sidecar(path)["validation"]["warnings"] == []
