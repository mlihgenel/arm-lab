"""Several datasets become one: the originals stay as they are, and every episode says which
dataset it came from."""

import json
import os
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from armlab.cli import main
from armlab.datasets_tools import validate
from armlab.recording import append_problem, list_datasets, read_sidecar, write_sidecar
from tests.test_dataset_compare import FIXTURE

pq = pytest.importorskip("pyarrow.parquet")
pa = pytest.importorskip("pyarrow")
pytest.importorskip("av")

JOINTS = [
    f"{j}.pos"
    for j in ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")
]
SHAPE = (64, 96, 3)  # the fixture's
FRAMES = 4
REAL = {"source": "real", "calibration": {"follower": "a" * 64, "leader": "b" * 64}}
SCENE = {"scene_id": "sim-1", "mujoco": "3.3", "gripper_turn": 0}
SIM = {"source": "sim", "sim": SCENE, "calibration": {"follower": "sim-1", "leader": "b" * 64}}


def record(path, values, *, task="pick", streaming=False):
    """A dataset written by the real recorder; every episode has its own joint values and grey."""
    from armlab.recording import LeRobotDatasetBackend

    robot = SimpleNamespace(
        name="so101_follower",
        action_features=dict.fromkeys(JOINTS, float),
        observation_features={**dict.fromkeys(JOINTS, float), "front": SHAPE},
        cameras={"front": object()},
    )
    backend = LeRobotDatasetBackend(
        robot,
        path,
        f"local/{path.name}",
        task,
        30,
        vcodec="h264",
        batch_encoding_size=1,
        image_writer_threads_per_camera=1,
        streaming_encode=streaming,
    )
    for value in values:
        for i in range(FRAMES):
            joints = {name: float(value + i * (n + 1)) for n, name in enumerate(JOINTS)}
            image = np.full(SHAPE, value, dtype=np.uint8)
            action = {name.removesuffix(".pos"): v + 0.5 for name, v in joints.items()}
            backend.add_frame({**joints, "front": image}, action)
        backend.save_episode()
    backend.close()


VALUES = {"a": [20, 40], "b": [60, 80, 100], "c": [120]}


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    pytest.importorskip("lerobot.datasets.aggregate")
    from armlab.hw import lerobot_compat

    if lerobot_compat.problem(lerobot_compat.installed_version()):
        pytest.skip("merging needs LeRobot 0.7")
    root = tmp_path_factory.mktemp("library")
    record(root / "a", VALUES["a"])
    record(root / "b", VALUES["b"], task="place", streaming=True)
    record(root / "c", VALUES["c"])
    return root


@pytest.fixture
def sets(library, tmp_path):
    """``sets("a", side)`` copies a recorded dataset and writes its record."""
    root = tmp_path / "sets"

    def make(name, side=REAL, *, to=None, rows=True, **changes):
        path = root / (to or name)
        shutil.copytree(library / name, path)
        count = len(VALUES[name])
        record = {"task": "pick", "recording_status": "complete", "episodes_saved": count, **side}
        if rows:
            record["episodes"] = [
                {"index": i, "frames": FRAMES, "timing_ok": True, "wall_s": 0.1 + i}
                for i in range(count)
            ]
            for row in record["episodes"]:
                if side.get("source"):
                    row["source"] = side["source"]
                if side.get("source") == "sim":
                    row["sim"] = {"seed": 7 + row["index"], "attempt": 0}
        write_sidecar(path, {**record, **changes})
        return path

    return make


class Context:
    def __init__(self, on=None):
        self.phases, self.on = [], on or {}

    def progress(self, fraction, phase):
        if phase not in self.phases:
            self.phases.append(phase)
            for start, act in self.on.items():
                if phase.startswith(start):
                    act()

    def log(self, line):
        pass

    def begin_commit(self):
        self.phases.append("commit")


def params(paths, name="all", root=None, given=None):
    return {
        "paths": [str(p) for p in paths],
        "write_root": str(root or paths[0].parent),
        "name": name,
        "given": given,
    }


def merge(*paths, name="all", given=None, ctx=None):
    from armlab.jobs import merge_datasets

    merge_datasets.run(params(paths, name, given=given), ctx or Context())
    return paths[0].parent / name


def plan(*paths, given=None, name="all"):
    from armlab.jobs import merge_datasets

    return merge_datasets.plan(list(paths), paths[0].parent, name, given)


def everything(*paths):
    return {
        p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
        for root in paths
        for p in [root, *root.rglob("*")]
    }


def digest(path):
    from armlab.dataset_revision import content_digest, manifest

    return content_digest(manifest(path))


def values(path):
    """Of every episode: its joint values, its grey and its task, read by LeRobot."""
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    dataset = LeRobotDataset(f"local/{path.name}", root=path, video_backend="pyav")
    found = {}
    for i in range(len(dataset)):
        row = dataset[i]
        episode = found.setdefault(
            row["episode_index"].item(), {"state": [], "action": [], "grey": [], "task": set()}
        )
        episode["state"].append(row["observation.state"].tolist())
        episode["action"].append(row["action"].tolist())
        episode["grey"].append(round(row["observation.images.front"].mean().item() * 255))
        episode["task"].add(row["task"])
    return [found[i] for i in sorted(found)]


def rows(path):
    return read_sidecar(path)["episodes"]


# ---------------------------------------------------------------- the data


def test_three_datasets_become_one(sets):
    paths = [sets("a"), sets("b"), sets("c")]
    before = everything(*paths)
    expected = [episode for path in paths for episode in values(path)]
    target = merge(*paths)
    assert everything(*paths) == before
    report = validate(target, save=False)
    assert report.ok and report.episodes == 6
    assert values(target) == expected
    assert [e["task"] for e in expected] == [{"pick"}] * 2 + [{"place"}] * 3 + [{"pick"}]
    for pattern in ("data/*/*.parquet", "videos/*/*/*.mp4", "meta/episodes/*/*.parquet"):
        assert len(list(target.glob(pattern))) == 6  # repair and delete need one per episode
    assert not list(target.parent.glob(".edit-*"))


def test_a_dataset_of_the_older_lerobot_line(sets, tmp_path):
    old = tmp_path / "sets/old"
    shutil.copytree(FIXTURE, old)
    write_sidecar(old, {"recording_status": "complete", "episodes_saved": 2, **REAL})
    new = sets("a")
    expected = values(old) + values(new)
    target = merge(old, new)
    assert validate(target, save=False).ok and values(target) == expected


# ---------------------------------------------------------------- where every episode is from


def test_every_episode_keeps_its_row_and_says_where_it_is_from(sets):
    a, b = sets("a"), sets("b", rows=False)
    side = read_sidecar(merge(a, b))
    assert [r["index"] for r in side["episodes"]] == [0, 1, 2, 3, 4]
    one, two = digest(a), digest(b)
    assert side["episodes"][1] == {
        "index": 1,
        "frames": FRAMES,
        "timing_ok": True,
        "wall_s": 1.1,
        "source": "real",
        "from": {"digest": one, "episode": 1},
    }
    # b has no rows: what is known is written, nothing is made up
    assert side["episodes"][3] == {
        "index": 3,
        "source": "real",
        "from": {"digest": two, "episode": 1},
    }
    assert side["merged"]["sources"] == [
        {"name": "a", "digest": one, "hub_revision": None, "episodes": 2, "source": "real"},
        {"name": "b", "digest": two, "hub_revision": None, "episodes": 3, "source": "real"},
    ]
    assert side["episodes_saved"] == 5 and side["recording_status"] == "complete"


def test_uploads_and_checks_of_the_originals_are_not_carried_over(sets):
    a = sets("a", sessions=[{"first_episode": 1}])
    hub = {"verified": True, "revision": "e" * 40, "digest": digest(a), "repo_id": "u/a"}
    write_sidecar(a, {**read_sidecar(a), "hub": hub, "transfers": [1], "revision": {"digest": "x"}})
    b = sets("b", hub={**hub, "digest": "of an earlier state"})
    side = read_sidecar(merge(a, b))
    assert not side.keys() & {"hub", "transfers", "revision", "sessions"}
    assert [s["hub_revision"] for s in side["merged"]["sources"]] == ["e" * 40, None]


def test_merging_again_keeps_the_first_origin(sets):
    a, b, c = sets("a"), sets("b"), sets("c")
    ab = merge(a, b, name="ab")
    abc = merge(ab, c, name="abc")
    side = read_sidecar(abc)
    assert [s["name"] for s in side["merged"]["sources"]] == ["a", "b", "c"]
    assert [r["from"] for r in side["episodes"]] == [
        *({"digest": digest(a), "episode": i} for i in range(2)),
        *({"digest": digest(b), "episode": i} for i in range(3)),
        {"digest": digest(c), "episode": 0},
    ]
    assert validate(abc, save=False).ok and values(abc) == values(ab) + values(c)


def test_a_dataset_cannot_be_merged_in_twice(sets):
    a, ab = sets("a"), merge(sets("a", to="a2"), sets("b"), name="ab")
    with pytest.raises(RuntimeError, match="same 2 episodes are in more than one dataset"):
        merge(ab, a, name="again")
    assert not (a.parent / "again").exists()


def test_origins_survive_deleting_episodes_and_repair(sets):
    from armlab.datasets_tools import repair
    from armlab.jobs import delete_episodes

    a, b = sets("a"), sets("b", SIM)
    target = merge(a, b)
    before, seen = rows(target), values(target)
    delete_episodes.run({"path": str(target), "episodes": [0, 3]}, Context())
    kept = [before[i] for i in (1, 2, 4)]
    assert rows(target) == [{**row, "index": i} for i, row in enumerate(kept)]
    assert [r["source"] for r in rows(target)] == ["real", "sim", "sim"]
    assert [v["state"] for v in values(target)] == [seen[i]["state"] for i in (1, 2, 4)]

    last = sorted(target.glob("videos/*/*/*.mp4"))[-1]
    last.write_bytes(b"")
    assert repair(target).status == "repaired"
    assert rows(target) == [{**row, "index": i} for i, row in enumerate(kept[:2])]
    assert read_sidecar(target)["merged"]


# ---------------------------------------------------------------- source and calibration


def unlabelled(side):
    return {k: v for k, v in side.items() if k != "source"}


@pytest.mark.parametrize(
    ("one", "two", "given", "source", "each"),
    [
        (REAL, REAL, None, "real", ["real", "real"]),
        (SIM, SIM, None, "sim", ["sim", "sim"]),
        (REAL, SIM, None, "mixed", ["real", "sim"]),
        (REAL, {**SIM, "source": "mock"}, None, "mixed", ["real", "mock"]),
        (unlabelled(REAL), unlabelled(REAL), None, None, [None, None]),
        (unlabelled(REAL), unlabelled(REAL), ["real", "real"], "real", ["real", "real"]),
        (unlabelled(REAL), SIM, ["real", None], "mixed", ["real", "sim"]),
        (REAL, SIM, ["real", None], "mixed", ["real", "sim"]),  # what is written, said again
    ],
)
def test_the_source_is_what_was_written_or_said(sets, one, two, given, source, each):
    result = plan(sets("a", one), sets("c", two), given=given)
    assert result.problems == []
    side = result.sidecar(["1" * 64, "2" * 64])
    assert side.get("source", None) == source and ("source" in side) == (source is not None)
    assert [r.get("source") for r in side["episodes"]] == [each[0], each[0], each[1]]
    assert all(("source" in r) == (r.get("source") is not None) for r in side["episodes"])
    assert [s["source"] for s in side["merged"]["sources"]] == each


@pytest.mark.parametrize(
    ("one", "two", "given", "code"),
    [
        (unlabelled(REAL), SIM, None, "source_needed"),
        (unlabelled(REAL), REAL, None, "source_needed"),
        (unlabelled(REAL), unlabelled(REAL), ["real", None], "source_needed"),
        (REAL, SIM, ["sim", None], "source_conflict"),
        ({"source": "real"}, SIM, None, "calibration_needed"),
        ({}, SIM, ["real", None], "calibration_needed"),
        ({**REAL, "source": "mixed", "episodes": []}, SIM, None, "source_unreadable"),
    ],
)
def test_nothing_is_guessed(sets, one, two, given, code):
    a, b = sets("a", one, rows="episodes" not in one), sets("c", two)
    result = plan(a, b, given=given)
    assert result.comparison.ok and [p["code"] for p in result.problems] == [code]
    assert result.problems[0]["datasets"] == ["a"] or given == ["real", None]
    with pytest.raises(RuntimeError):
        merge(a, b, given=given)
    assert not (a.parent / "all").exists()


def test_the_calibration_comes_from_the_real_arm_only(sets):
    def follower(*paths):
        side = plan(*paths).sidecar(["1" * 64] * len(paths))
        return side["calibration"].get("follower")

    a = sets("a")
    assert follower(sets("b", SIM), a) == "a" * 64
    assert follower(a, sets("c", {"source": "real"})) == "a" * 64
    # Without a real arm the scene stays: an empty field would switch the check on Run off.
    assert follower(sets("b", SIM, to="b2"), sets("c", SIM, to="c2")) == "sim-1"


def test_a_model_of_simulated_datasets_is_refused_by_an_arm(sets):
    from armlab import policymodels
    from tests.test_worker import Rig
    from tests.test_worker_policy import C, load

    calibration = policymodels._calibration(merge(sets("b", SIM), sets("c", SIM)))
    assert calibration == "sim-1"
    rig = Rig()
    try:
        rig.worker.set_clients(1)
        rig.cmd(C.CONNECT)
        load(rig, calibration=calibration)
        assert rig.wait_for(lambda s: s.policy.start_problem == "calibration")
    finally:
        rig.close()


def test_the_simulation_is_kept_with_its_episodes(sets):
    a, b = sets("b", SIM), sets("c", SIM)
    side = plan(a, b).sidecar(["1" * 64, "2" * 64])
    assert side["sim"] == SCENE
    assert [r["sim"]["seed"] for r in side["episodes"]] == [7, 8, 9, 7]
    other = sets("c", {**SIM, "sim": {**SCENE, "gripper_turn": 90}}, to="turned")
    for paths in ((a, other), (a, sets("a"))):
        side = plan(*paths).sidecar(["1" * 64, "2" * 64])
        assert "sim" not in side
        assert side["merged"]["sources"][0]["sim"] == SCENE


def test_a_mixed_dataset_merged_again(sets):
    mixed = merge(sets("a"), sets("b", SIM), name="mixed")
    side = read_sidecar(merge(mixed, sets("c"), name="more"))
    assert side["source"] == "mixed" and side["calibration"]["follower"] == "a" * 64
    assert [r["source"] for r in side["episodes"]] == ["real"] * 2 + ["sim"] * 3 + ["real"]
    assert [s["source"] for s in side["merged"]["sources"]] == ["real", "sim", "real"]


def test_an_added_dataset_does_not_get_this_users_license(sets):
    from armlab.hub import card_license

    added = {"source": "hub", "license": "cc-by-4.0"}
    both = merge(sets("a", imported=added), sets("c", imported=added), name="both")
    assert card_license(both, "apache-2.0") == "cc-by-4.0"
    own = merge(sets("a", to="a2", imported=added), sets("b"), name="own")
    assert card_license(own, "apache-2.0") is None
    assert card_license(own, "mit", explicit=True) == "mit"
    assert card_license(sets("c", to="plain"), "apache-2.0") == "apache-2.0"


# ---------------------------------------------------------------- using the result


def test_a_merged_dataset_cannot_be_continued(sets):
    target = merge(sets("a"), sets("c"))
    assert "merged" in append_problem(target, 30, REAL["calibration"])
    assert append_problem(sets("b"), 30, REAL["calibration"]) is None


def test_a_transfer_keeps_what_the_receiver_needs(sets):
    from armlab.transfer_files import sidecar_payload

    mixed = merge(sets("a"), sets("b", SIM))
    sent = json.loads(sidecar_payload(read_sidecar(mixed)))
    assert sent["source"] == "mixed"
    assert [(r["index"], r["source"]) for r in sent["episodes"]] == [
        (0, "real"),
        (1, "real"),
        (2, "sim"),
        (3, "sim"),
        (4, "sim"),
    ]
    assert all(r.keys() == {"index", "source", "from"} for r in sent["episodes"])
    assert "name" not in json.dumps(sent["merged"])  # what the folders here are called
    plain = json.loads(sidecar_payload(read_sidecar(sets("c"))))
    assert not plain.keys() & {"merged", "episodes"}


def test_a_transfer_names_nothing_of_this_computer(sets):
    """The payload may go to a public repository."""
    hub = {"verified": True, "revision": "e" * 40, "repo_id": "somebody/private-name"}
    a = sets("a", to="secret-one", imported={"source": "hub", "repo_id": "x/secret-three"})
    write_sidecar(a, {**read_sidecar(a), "hub": {**hub, "digest": digest(a)}})
    target = merge(a, sets("b", SIM, to="secret-two"))
    assert read_sidecar(target)["merged"]["sources"][0]["hub_revision"] == "e" * 40
    from armlab.transfer_files import sidecar_payload

    sent = sidecar_payload(read_sidecar(target)).decode()
    for private in ("secret", "somebody", "e" * 40, str(target.parent), "hub_revision"):
        assert private not in sent


def test_the_payload_of_other_datasets_stays_the_same():
    from armlab.transfer_files import sidecar_payload

    record = {
        "episodes": [{"index": 0, "source": "real"}],
        "recording_status": "complete",
        "calibration": {"follower": "a"},
        "task": "pick",
        "hub": {},
    }
    assert sidecar_payload(record) == (
        b'{"task": "pick", "calibration": {"follower": "a"}, "recording_status": "complete"}'
    )


def import_folder(source, root, name):
    from armlab import dataset_import as imports

    root.mkdir()
    approval = imports.inspect(imports.Source("folder", source), root)["approval"]
    ctx = Context()
    ctx.record = {"id": "0" * 12}
    wanted = {"path": str(source), "write_root": str(root), "name": name, "approval": approval}
    imports.run_folder(wanted, ctx)
    return root / name


def test_merged_sent_and_added_again(sets, tmp_path):
    from armlab import policymodels
    from armlab.transfer_files import stage_dataset
    from tests.test_policymodels import config

    target = merge(sets("a"), sets("b", SIM))
    with stage_dataset(target) as (stage, _):
        shutil.copytree(stage, tmp_path / "sent")
    back = import_folder(tmp_path / "sent", tmp_path / "other", "back")
    side = read_sidecar(back)
    assert side["source"] == "mixed" and "merged" in side
    kept = [{k: r[k] for k in ("index", "source", "from")} for r in rows(target)]
    assert side["episodes"] == kept
    assert append_problem(back, 30, REAL["calibration"])
    small = config()
    small["input_features"]["observation.images.front"]["shape"] = [3, *SHAPE[:2]]
    for data in (target, tmp_path / "sent", back):
        found = policymodels.facts(small, data)
        assert set(found["start"].values()) == {30.0}  # of 20 and 40; the simulated: 60 to 100
        assert found["calibration"] == "a" * 64


def test_a_received_record_is_not_trusted():
    from armlab.transfer_files import merged_record

    for merged in (None, 3, [], {}, {"sources": 1}, {"sources": [1, {}, {"digest": "x"}]}):
        assert merged_record({"merged": merged}) == {"merged": {"sources": []}, "episodes": []}
    odd = {
        "merged": {"sources": [{"digest": "a" * 64, "episodes": 1, "source": ["real"], "x": 1}]},
        "source": "made up",
        "episodes": [
            1,
            {"index": "0"},
            {"index": True},
            {"index": 0, "source": "made up", "from": 3},
            {"index": 1, "source": "mixed", "from": {"digest": "a" * 64, "episode": -1}},
            {"index": 2, "source": "sim", "from": {"digest": "a" * 64, "episode": 5, "x": 1}},
        ],
    }
    assert merged_record(odd) == {
        "merged": {"sources": [{"digest": "a" * 64, "episodes": 1}]},
        "episodes": [
            {"index": 0},
            {"index": 1},
            {"index": 2, "source": "sim", "from": {"digest": "a" * 64, "episode": 5}},
        ],
    }
    assert merged_record({"source": "sim", "episodes": []}) == {}


def policy_data(folder, starts, side):
    from tests.test_policymodels import dataset, info

    dataset(folder, info(total_episodes=len(starts)), starts, sidecar=False)
    for number, file in enumerate(sorted(folder.glob("data/*/*.parquet"))):
        table = pq.ParquetFile(file).read()
        table = table.append_column("episode_index", pa.array([number] * len(table)))
        pq.write_table(table, file)
    write_sidecar(folder, side)
    return folder


def test_a_model_starts_where_the_real_arm_did(tmp_path):
    """Three simulated episodes outnumber two real ones."""
    from armlab import policymodels
    from tests.test_policymodels import config

    calibration = {"follower": "c" * 64}
    side = {
        "source": "mixed",
        "calibration": calibration,
        "episodes": [
            {"index": i, "source": s} for i, s in enumerate(["real", "sim", "sim", "real", "sim"])
        ],
    }
    starts = (10.0, 80.0, 81.0, 20.0, 82.0)
    found = policymodels.facts(config(), policy_data(tmp_path / "mixed", starts, side))
    assert set(found["start"].values()) == {15.0} and found["calibration"] == "c" * 64
    one_source = [{"index": i, "source": "sim"} for i in range(5)]
    for name, source, listed in (("sim", "sim", one_source), ("old", None, [])):  # as before
        other = {"source": source, "calibration": calibration, "episodes": listed}
        data = policy_data(tmp_path / name, starts, other)
        assert set(policymodels.facts(config(), data)["start"].values()) == {80.0}
    more = [*side["episodes"], {"index": 5, "source": "real"}]
    for n, listed in enumerate((side["episodes"][:-1], more, [], None, "x")):
        data = policy_data(tmp_path / f"unclear{n}", starts, {**side, "episodes": listed})
        with pytest.raises(ValueError, match="which of its episodes are real"):
            policymodels.facts(config(), data)
    for n, empty in enumerate(({}, {"follower": None}, None)):
        data = policy_data(tmp_path / f"empty{n}", starts, {**side, "calibration": empty})
        with pytest.raises(ValueError, match="calibrated"):
            policymodels.facts(config(), data)


# ---------------------------------------------------------------- when something goes wrong


def failing_merge(monkeypatch, act):
    from armlab.hw import lerobot_compat

    real = lerobot_compat.merge_datasets

    def changed(paths, repo_id, target):
        real(paths, repo_id, target)
        act(target)

    monkeypatch.setattr(lerobot_compat, "merge_datasets", changed)


def left(root):
    return sorted(p.name for p in root.iterdir())


def test_a_full_disk_leaves_nothing(sets, monkeypatch):
    a, b = sets("a"), sets("b")
    before = everything(a, b)

    def full(target):
        raise OSError(28, "No space left on device")

    failing_merge(monkeypatch, full)
    with pytest.raises(OSError, match="No space"):
        merge(a, b)
    assert left(a.parent) == ["a", "b"] and everything(a, b) == before


def test_too_little_space_is_known_before_it_starts(sets, monkeypatch):
    a, b = sets("a"), sets("b")
    monkeypatch.setattr("armlab.recording.free_bytes", lambda folder: 1000)
    result = plan(a, b)
    assert [p["code"] for p in result.problems] == ["disk"]
    assert "disk space" in result.problems[0]["message"]


def test_the_name_is_taken_while_it_works(sets):
    a, b = sets("a"), sets("b")
    ctx = Context({"checking the result": lambda: (a.parent / "all").mkdir()})
    with pytest.raises(ValueError, match="already exists"):
        merge(a, b, ctx=ctx)
    assert left(a.parent) == ["a", "all", "b"] and not list((a.parent / "all").iterdir())
    with pytest.raises(ValueError, match="already exists"):
        merge(a, b)


@pytest.mark.parametrize("name", ["../x", "Bad Name", ""])
def test_the_name_follows_the_usual_rules(sets, name):
    with pytest.raises(ValueError, match="name"):
        merge(sets("a"), sets("b"), name=name)


def test_an_original_that_changes_meanwhile(sets, monkeypatch):
    a, b = sets("a"), sets("b")

    def change(target):
        file = b / "meta/stats.json"
        file.write_text(file.read_text() + " ")

    failing_merge(monkeypatch, change)
    with pytest.raises(RuntimeError, match="b changed while it was being merged"):
        merge(a, b)
    assert left(a.parent) == ["a", "b"]


def test_episodes_in_another_order_are_noticed(sets, monkeypatch):
    """The rows say which episode came from where: that must hold for the data itself."""
    a, b = sets("a"), sets("c")

    def swap(target):
        files = sorted(target.glob("data/*/*.parquet"))[1:3]
        tables = [pq.ParquetFile(f).read() for f in files]
        for file, table, index in zip(files, reversed(tables), (1, 2), strict=True):
            place = table.column_names.index("episode_index")
            column = pa.array([index] * len(table), pa.int64())
            pq.write_table(table.set_column(place, "episode_index", column), file)

    failing_merge(monkeypatch, swap)
    with pytest.raises(RuntimeError, match="order"):
        merge(a, b)
    assert left(a.parent) == ["a", "c"]


def test_killed_while_writing(sets):
    a, b = sets("a"), sets("b")
    before = everything(a, b)
    script = textwrap.dedent(
        f"""
        import os
        from armlab.hw import lerobot_compat
        from armlab.jobs import merge_datasets
        from tests.test_dataset_merge import Context
        real = lerobot_compat.merge_datasets
        def die(*args):
            real(*args)
            os._exit(7)
        lerobot_compat.merge_datasets = die
        merge_datasets.run({params([a, b])!r}, Context())
        """
    )
    root = Path(__file__).parents[1]
    env = {**os.environ, "PYTHONPATH": str(root)}
    done = subprocess.run([sys.executable, "-c", script], env=env, cwd=root, timeout=120)
    assert done.returncode == 7 and everything(a, b) == before
    assert left(a.parent) == [".edit-all", "a", "b"]
    assert {d["name"] for d in list_datasets(a.parent, [])} == {"a", "b"}
    assert validate(merge(a, b), save=False).ok
    assert left(a.parent) == ["a", "all", "b"]


# ---------------------------------------------------------------- the queue


@pytest.fixture
def manager(tmp_path):
    from armlab.jobs import Store
    from armlab.jobs.manager import JobManager

    manager = JobManager(Store(tmp_path / "jobs"))
    yield manager
    for job_id in list(manager._procs):
        manager.store.request_cancel(job_id)
        manager._procs[job_id].wait(20)


def wait(manager, job_id, *states):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        manager.poll()
        if (record := manager.store.get(job_id))["state"] in states:
            return record
        time.sleep(0.05)
    pytest.fail(f"still {record['state']}: {manager.store.log_tail(job_id)}")


def test_a_job_holds_every_dataset_and_can_be_cancelled(sets, manager):
    from armlab.jobs import busy_dataset
    from armlab.jobs.manager import Refused

    a, b = sets("a"), sets("b")
    before = everything(a, b)
    job = manager.submit("merge_datasets", "all", params([a, b]))
    for name in ("a", "b", "all"):
        assert busy_dataset(name, manager.store) and manager.dataset_busy(name)
        with pytest.raises(Refused, match="working on"):
            manager.submit("delete_episodes", name, {})
    assert not manager.dataset_busy("c")
    wait(manager, job["id"], "running")
    manager.cancel(job["id"])
    assert wait(manager, job["id"], "cancelled", "done")["state"] == "cancelled"
    assert not (a.parent / "all").exists() and everything(a, b) == before
    assert not manager.dataset_busy("a")

    job = manager.submit("merge_datasets", "all", params([a, b]))
    record = wait(manager, job["id"], "done", "failed")
    assert record["state"] == "done", record["message"]
    assert record["result"]["episodes"] == 5 and left(a.parent) == ["a", "all", "b"]


def test_a_job_does_not_start_while_an_original_is_in_use(sets, manager):
    from armlab.jobs import lock_dataset
    from armlab.jobs.manager import Refused

    a, b = sets("a"), sets("b")
    with lock_dataset(b, manager.store), pytest.raises(Refused, match="'b'"):
        manager.submit("merge_datasets", "all", params([a, b]))
    manager._recording = lambda: "take"
    with pytest.raises(Refused, match="finish the recording"):
        manager.submit("merge_datasets", "all", params([a, b]))
    assert not [r for r in manager.store.list() if r["state"] in ("queued", "running")]


def test_a_damaged_job_record_keeps_every_dataset(tmp_path):
    from armlab.jobs import Store, busy_dataset

    store = Store(tmp_path / "jobs")
    record = store.new("merge_datasets", "all", params([tmp_path / "a", tmp_path / "b"]))
    file = store.folder / f"{record['id']}.json"
    file.write_text(file.read_text()[:-3])
    assert [busy_dataset(n, store) for n in ("all", "a", "b", "c")] == [True, True, True, False]


# ---------------------------------------------------------------- command line


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    monkeypatch.setattr("armlab.cli.dataset._agent_status", lambda args: {})

    def run(*args):
        code = main(["dataset", "merge", *map(str, args), "--device", "mock"])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    run.root = tmp_path / "data/datasets"
    return run


def test_cli_plans_then_merges(sets, cli):
    a, b = sets("a"), sets("b", SIM)
    code, out, _ = cli(a, b, "--output", "all", "--dry-run")
    assert code == 0 and "These datasets can be merged: 5 episodes, 20 frames." in out
    summary = "2 real + 3 simulated episodes, 60% of the frames are simulated."
    assert summary in out and f"Would create {cli.root / 'all'}" in out
    assert not cli.root.exists()
    code, out, _ = cli(a, b, "--output", "all")
    assert code == 0 and summary in out and f"Created {cli.root / 'all'}" in out
    assert validate(cli.root / "all", save=False).episodes == 5
    code, _, err = cli(a, b, "--output", "all")
    assert code == 2 and "already exists" in err


def test_cli_json(sets, cli):
    a, b = sets("a"), sets("b", SIM)
    code, out, _ = cli(a, b, "--output", "all", "--json", "--dry-run")
    result = json.loads(out)
    assert code == 0 and result["ok"] and result["created"] is None
    assert result["comparison"]["episodes"] == 5
    assert result["by_source"] == {
        "real": {"episodes": 2, "frames": 8},
        "sim": {"episodes": 3, "frames": 12},
    }
    code, out, _ = cli(a, b, "--output", "all", "--json")
    assert code == 0 and json.loads(out)["created"] == str(cli.root / "all")


def test_cli_asks_for_a_missing_source(sets, cli):
    a, b = sets("a", unlabelled(REAL)), sets("b", SIM)
    code, out, _ = cli(a, b, "--output", "all")
    assert code == 1 and "--source a=real" in out and not (cli.root / "all").exists()
    code, out, _ = cli(a, b, "--output", "all", "--dry-run", "--source", "a=real")
    assert code == 0 and "2 real + 3 simulated" in out
    for wrong in ("a=fake", "a", "nope=real"):
        code, _, err = cli(a, b, "--output", "all", "--source", wrong)
        assert code == 2 and "--source" in err


def test_cli_blocked(sets, cli):
    a, b = sets("a"), sets("a", to="copy")
    code, out, _ = cli(a, b, "--output", "all", "--json")
    result = json.loads(out)
    assert code == 1 and not result["ok"]
    assert [x["code"] for x in result["comparison"]["blockers"]] == ["same_episodes"]


@pytest.mark.parametrize(
    ("status", "why"),
    [({"job": {"dataset": "take"}}, "recording"), ({"state": "POLICY"}, "running model")],
)
def test_cli_waits_for_the_arm(sets, cli, monkeypatch, status, why):
    monkeypatch.setattr("armlab.cli.dataset._agent_status", lambda args: status)
    code, out, err = cli(sets("a"), sets("b"), "--output", "all")
    assert (code, out) == (2, "") and why in err and not (cli.root / "all").exists()


def test_cli_holds_the_datasets_and_the_name(sets, cli):
    from armlab.jobs import lock_dataset

    a, b = sets("a"), sets("b")
    for path in (b, cli.root / "all"):
        with lock_dataset(path):
            code, _, err = cli(a, b, "--output", "all")
        assert code == 2 and "working on" in err


def test_a_lerobot_that_does_not_fit_is_refused_before_anything_is_read(monkeypatch):
    from armlab.hw import lerobot_compat

    monkeypatch.setattr(lerobot_compat, "installed_version", lambda: "0.4.4")
    assert "LeRobot 0.4.4 is not supported" in lerobot_compat.problem(
        lerobot_compat.installed_version()
    )
    monkeypatch.setattr(lerobot_compat, "installed_version", lambda: None)
    assert "not installed" in lerobot_compat.problem(lerobot_compat.installed_version())
