"""Models on this computer: what is read from their data, how they are fetched, and their tries."""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from armlab import hfjobs, policymodels
from armlab.config import load_device
from armlab.hw.base import JOINTS
from armlab.jobs import Store, import_hub, pull_model
from armlab.jobs.runner import Context
from armlab.paths import BUILTIN_DEVICES

pa = pytest.importorskip("pyarrow")
pq = pytest.importorskip("pyarrow.parquet")

RUN = "0123456789ab"
MODEL_SHA, DATA_SHA = "a" * 40, "b" * 40
NAMES = [f"{j}.pos" for j in JOINTS]
STATS = "policy_preprocessor_step_3_normalizer_processor.safetensors"


def info(**changes):
    vector = {"dtype": "float32", "names": NAMES, "shape": [6]}
    camera = {"dtype": "video", "shape": [480, 640, 3], "names": ["height", "width", "channels"]}
    features = {
        "observation.state": vector,
        "action": vector,
        "observation.images.front": camera,
        **changes.pop("features", {}),
    }
    base = {"codebase_version": "v3.0", "fps": 30, "total_frames": 6, "total_episodes": 3}
    return {**base, "features": features, **changes}


def config(**inputs):
    return {
        "type": "act",
        "input_features": {
            "observation.state": {"type": "STATE", "shape": [6]},
            "observation.images.front": {"type": "VISUAL", "shape": [3, 480, 640]},
            **inputs,
        },
        "output_features": {"action": {"type": "ACTION", "shape": [6]}},
    }


def dataset(folder, meta=None, starts=(10.0, 12.0, 50.0), sidecar=True):
    """Three episodes of two frames; each starts with all joints at one of ``starts``."""
    (folder / "meta").mkdir(parents=True)
    (folder / "meta/info.json").write_text(json.dumps(meta or info()))
    if sidecar:
        side = {"calibration": {"follower": "c" * 64, "leader": "d" * 64}}
        (folder / "meta/armlab.json").write_text(json.dumps(side))
    for number, start in enumerate(starts):  # one file per episode, as LeRobot may split them
        rows = [[float(start)] * 6, [99.0] * 6]
        table = pa.table({"observation.state": rows, "frame_index": [0, 1]})
        path = folder / f"data/chunk-000/file-{number:03}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(table, path)
    return folder


# ------------------------------------------------------------------ what the data says


def test_the_start_is_the_middle_of_all_first_frames(tmp_path):
    facts = policymodels.facts(config(), dataset(tmp_path / "d"))
    assert facts["start"] == dict.fromkeys(JOINTS, 12.0)  # one odd episode does not move it
    assert facts["fps"] == 30 and facts["cameras"] == {"front": [480, 640]}
    assert facts["calibration"] == "c" * 64


def test_data_of_other_programs_has_no_calibration_to_compare(tmp_path):
    facts = policymodels.facts(config(), dataset(tmp_path / "d", sidecar=False))
    assert facts["calibration"] is None


def test_the_calibration_of_older_recordings_is_found_too(tmp_path):
    data = dataset(tmp_path / "d")
    (data / "meta/armlab.json").rename(data / "meta/robotlab.json")
    assert policymodels.facts(config(), data)["calibration"] == "c" * 64


def turned(turn, **more):
    return {"source": "sim", "sim": {"scene": "cube", "gripper_turn": turn}, **more}


@pytest.mark.parametrize(
    ("side", "expected"),
    [
        (turned(270), 270),
        (turned(0), 0),
        (turned(45), None),
        (turned(True), None),
        ({"source": "sim", "sim": {"scene": "cube"}}, None),
        ({"source": "sim", "sim": "cube"}, None),
        ({"source": "real"}, None),
        ({}, None),
        ({"source": "sim", "merged": {"sources": [turned(90), turned(90)]}}, 90),
        ({"source": "sim", "merged": {"sources": [turned(90), turned(270)]}}, None),
        ({"source": "mixed", "merged": {"sources": [turned(90), {"source": "real"}]}}, None),
        ({"source": "sim", "merged": {"sources": []}}, None),
        ({"source": "sim", "merged": {"sources": "x"}}, None),
    ],
)
def test_how_the_simulated_gripper_was_turned_in_the_recordings(tmp_path, side, expected):
    assert policymodels.recorded_turn(side) == expected
    data = dataset(tmp_path / "d")
    if side.get("source") != "mixed":  # that one has to say more about its episodes
        side = {"calibration": {"follower": "c" * 64}, **side}
        (data / "meta/armlab.json").write_text(json.dumps(side))
        assert policymodels.facts(config(), data)["gripper_turn"] == expected


SWAPPED = {"dtype": "float32", "names": [NAMES[1], NAMES[0], *NAMES[2:]], "shape": [6]}


@pytest.mark.parametrize(
    ("meta", "trained", "starts", "why"),
    [
        (info(features={"action": SWAPPED}), config(), (1,), "joints"),
        (info(features={"observation.state": SWAPPED}), config(), (1,), "joints"),
        (info(fps=0), config(), (1,), "rate"),
        (info(), {**config(), "type": "diffusion"}, (1,), "ACT"),
        (
            info(),
            config(**{"observation.images.top": {"type": "VISUAL", "shape": [3, 480, 640]}}),
            (1,),
            "top",
        ),
        (info(), config(), (math.nan,), "start"),
        (info(), config(), (), "start"),
    ],
)
def test_a_model_that_does_not_fit_its_data_is_refused(tmp_path, meta, trained, starts, why):
    with pytest.raises(ValueError, match=why):
        policymodels.facts(trained, dataset(tmp_path / "d", meta, starts))


def device(**camera):
    d = load_device(BUILTIN_DEVICES / "mock.yaml")
    front = d.cameras["front"]
    d.cameras = {"front": front.model_copy(update=camera), "wrist": front}
    return d


def test_the_cameras_of_the_device_must_be_those_of_the_recordings():
    facts = {"cameras": {"front": [480, 640]}}
    assert policymodels.device_problems(facts, device()) == []  # one more is no problem
    assert "640x480" in policymodels.device_problems(facts, device(width=1280, height=720))[0]
    assert "top" in policymodels.device_problems({"cameras": {"top": [480, 640]}}, device())[0]


# ------------------------------------------------------------------ fetching


FILES = {
    "config.json": json.dumps(config()).encode(),
    "model.safetensors": b"weights",
    "policy_preprocessor.json": json.dumps(
        {"steps": [{"registry_name": "normalizer_processor", "state_file": STATS}]}
    ).encode(),
    "policy_postprocessor.json": json.dumps({"steps": []}).encode(),
    STATS: b"numbers",
}
PARAMS = {
    "id": RUN,
    "repo": "me/demo-act",
    "revision": MODEL_SHA,
    "dataset": "me/demo",
    "dataset_revision": DATA_SHA,
}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """A Hub with one model and its data; ``hub.broken`` changes a file on the way."""
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    model = tmp_path / "hub-model"
    model.mkdir()
    for name, data in {**FILES, "README.md": b"-", "checkpoints/1/x": b"big"}.items():
        (model / name).parent.mkdir(parents=True, exist_ok=True)
        (model / name).write_bytes(data)
    data = dataset(tmp_path / "hub-data")
    (data / "videos").mkdir()
    (data / "videos/a.mp4").write_bytes(b"film")
    roots = {("me/demo-act", MODEL_SHA): model, ("me/demo", DATA_SHA): data}
    state = SimpleNamespace(asked=[], broken=None, model=model)

    def sizes(repo, revision, kind):
        root = roots[repo, revision]
        found = {}
        for path in root.rglob("*"):
            if path.is_file():
                raw = path.read_bytes()
                name = path.relative_to(root).as_posix()
                found[name] = (len(raw), hashlib.sha256(raw).hexdigest())
        return found

    def download(ctx, stage, repo, sha, wanted, repo_type="dataset"):
        state.asked.append((repo, repo_type, sorted(wanted)))
        for name in wanted:
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(roots[repo, sha] / name, target)
            if name == state.broken:
                target.write_bytes(b"x" * target.stat().st_size)

    monkeypatch.setattr(hfjobs, "file_sizes", sizes)
    monkeypatch.setattr(
        hfjobs,
        "model_json",
        lambda repo, sha, name: json.loads(roots[repo, sha].joinpath(name).read_text()),
    )
    monkeypatch.setattr(import_hub, "_download", download)
    return state


def pull(**changes):
    store = Store()
    ctx = Context(store, store.new("pull_model", None, {}))
    try:
        return pull_model.run({**PARAMS, **changes}, ctx)
    finally:
        assert not ctx.transfer_path.exists()


def test_a_model_is_fetched_with_what_it_needs_and_nothing_else(hub):
    assert policymodels.read(RUN) is None
    pull()
    found = policymodels.read(RUN)
    assert found["revision"] == MODEL_SHA and found["start"]["gripper"] == 12.0
    assert {p.name for p in policymodels.weights(RUN).iterdir()} == set(FILES)
    (_, data_kind, data_names), (_, kind, names) = hub.asked  # the small part first
    assert kind == "model" and set(names) == set(FILES)
    assert data_kind == "dataset" and not any(n.startswith("videos/") for n in data_names)


def test_the_downloading_process_asks_for_a_model_at_its_commit(tmp_path):
    """The real child process, with a stand-in for the library that would use the network."""
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib/huggingface_hub.py").write_text(
        "import json, pathlib\n"
        "def snapshot_download(**kw):\n"
        "    pathlib.Path(kw['local_dir'], 'asked.json').write_text(json.dumps(kw, default=str))\n"
    )
    stage = tmp_path / "stage"
    stage.mkdir()
    ask = json.dumps([str(stage), "me/demo-act", MODEL_SHA, ["config.json"], "model"])
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(tmp_path / "lib"), os.getcwd()])}
    command = [sys.executable, "-m", "armlab.jobs.import_hub"]
    subprocess.run(command, input=ask.encode(), env=env, check=True, timeout=30)
    asked = json.loads((stage / "asked.json").read_text())
    assert asked["repo_type"] == "model" and asked["revision"] == MODEL_SHA
    assert asked["allow_patterns"] == ["config.json"]


def test_a_file_that_changed_on_the_way_is_refused(hub):
    hub.broken = "model.safetensors"
    with pytest.raises(ValueError, match="model.safetensors"):
        pull()
    assert policymodels.read(RUN) is None


def test_a_failed_second_download_keeps_the_first(hub):
    pull()
    hub.broken = "model.safetensors"
    with pytest.raises(ValueError):
        pull()
    assert policymodels.read(RUN) is not None


def test_a_model_without_its_statistics_is_refused(hub):
    (hub.model / STATS).unlink()
    with pytest.raises(Exception, match="not complete"):
        pull()


def test_a_full_disk_is_noticed_before_the_download(hub, monkeypatch):
    monkeypatch.setattr(pull_model.shutil, "disk_usage", lambda _: SimpleNamespace(free=10))
    with pytest.raises(ValueError, match="space"):
        pull()
    assert hub.asked == []


@pytest.mark.parametrize("damage", ["manifest", "weights", "other"])
def test_a_damaged_copy_counts_as_not_downloaded(hub, damage):
    pull()
    manifest = policymodels.folder(RUN) / "armlab.json"
    if damage == "manifest":
        manifest.write_text("{")
    elif damage == "weights":
        (policymodels.weights(RUN) / "model.safetensors").unlink()
    else:
        manifest.write_text(json.dumps({"fps": 30}))
    assert policymodels.read(RUN) is None


@pytest.mark.parametrize("name", ["../x", "", "0123456789AB", "0123456789ab/.."])
def test_only_ids_name_a_folder(name):
    with pytest.raises(KeyError):
        policymodels.folder(name)


# ------------------------------------------------------------------ tries


def test_tries_are_counted_and_can_be_corrected(hub):
    assert policymodels.tries(RUN) == []
    policymodels.note(RUN, "aaaaaaaaaaaa", True, 12.5, "stop", "real")
    policymodels.note(RUN, "bbbbbbbbbbbb", False, 25.0, "time", "real")
    policymodels.note(RUN, "bbbbbbbbbbbb", True, 25.0, "time", "real")  # pressed the wrong one
    assert [t["worked"] for t in policymodels.tries(RUN)] == [True, True]
    pull()  # a new download keeps them
    assert len(policymodels.tries(RUN)) == 2


def test_old_tries_have_an_unknown_target(hub):
    policymodels.note(RUN, "aaaaaaaaaaaa", True, 12.5, "stop", "sim")
    path = policymodels.tries_file(RUN)
    old = {"id": "cccccccccccc", "worked": True, "seconds": 1.0, "end": "time", "at": "x"}
    path.write_text(json.dumps([old, *json.loads(path.read_text())]))
    assert [t["target"] for t in policymodels.tries(RUN)] == ["unknown", "sim"]
    policymodels.note(RUN, "bbbbbbbbbbbb", False, 25.0, "time", "real")
    assert "target" not in json.loads(path.read_text())[0], "nothing is made up in the file"


def test_a_result_that_is_taken_back_goes(hub):
    policymodels.note(RUN, "aaaaaaaaaaaa", None, 1.0, "stop", "real")
    assert not policymodels.tries_file(RUN).exists()
    policymodels.note(RUN, "aaaaaaaaaaaa", True, 1.0, "stop", "real")
    policymodels.note(RUN, "aaaaaaaaaaaa", None, 1.0, "stop", "real")
    assert policymodels.tries(RUN) == []


def test_a_damaged_list_of_tries_is_not_overwritten(hub):
    policymodels.note(RUN, "aaaaaaaaaaaa", True, 1.0, "time", "real")
    path = policymodels.tries_file(RUN)
    path.write_text("{")
    assert policymodels.tries(RUN) == []
    with pytest.raises(ValueError, match="read"):
        policymodels.note(RUN, "bbbbbbbbbbbb", True, 1.0, "time", "real")
    assert path.read_text() == "{"
