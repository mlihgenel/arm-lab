"""The training recipe, the cost limit and the run records: no network, no LeRobot."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from armlab import paths, training

COMMIT = "a" * 40


def spec(**changes):
    values = dict(dataset="me/demo", revision=COMMIT, output="me/demo-act-1", steps=2000)
    return training.TrainSpec(**{**values, **changes})


def test_the_command_pins_the_versions_and_the_data_commit():
    command = spec().command()
    assert command[:2] == ["uv", "run"]
    assert "lerobot[training]==0.7.1" in command
    assert command[command.index("--exclude-newer") + 1] == training.PACKAGES_BEFORE
    for option in (
        "--dataset.repo_id=me/demo",
        f"--dataset.revision={COMMIT}",
        "--dataset.video_backend=pyav",
        "--policy.type=act",
        "--policy.device=cuda",
        "--policy.repo_id=me/demo-act-1",
        "--policy.private=true",
        "--policy.push_to_hub=true",
        "--save_checkpoint_to_hub=true",
        "--steps=2000",
        "--batch_size=8",
        "--seed=1000",
        "--trackio.enable=false",  # on by default: it would open a Space in the user's account
    ):
        assert command.count(option) == 1, option
    assert ":latest" not in training.IMAGE and ":" in training.IMAGE


@pytest.mark.parametrize(
    "changes",
    [
        {"steps": 0},
        {"steps": True},
        {"steps": "2000"},
        {"steps": 10**9},
        {"batch_size": 0},
        {"batch_size": 1000},
        {"save_freq": 0},
        {"revision": "main"},
        {"revision": "a" * 39},
        {"dataset": "demo"},
        {"output": "me/../x"},
        {"output": "me/x --job.target=h200"},
        {"policy": "smolvla"},
        {"extra_args": ["--x"]},
    ],
)
def test_bad_values_are_refused(changes):
    with pytest.raises(ValidationError):
        spec(**changes)


def test_checkpoints_are_never_further_apart_than_the_run():
    assert spec(steps=300).save_freq == 300
    assert spec(steps=50_000).save_freq == 10_000


def test_the_digest_names_the_recipe_and_not_its_output():
    assert spec().digest() == spec(output="me/other").digest()
    assert spec().digest() != spec(steps=2001).digest()
    assert spec().digest() != spec(revision="b" * 40).digest()


def test_the_digest_of_a_recipe_stays_what_it_was():
    """Records of earlier trainings hold it. How often the loss is printed changes no model."""
    recipe = spec(dataset="me/data", output="me/model")
    if (training.LEROBOT, training.PACKAGES_BEFORE) != ("lerobot[training]==0.7.1", "2026-12-20"):
        pytest.skip("the packages changed, and the digest with them")
    assert recipe.digest() == "bf3f1309b8919f92c7dfbcfdf9ca01e3d968d2c24e27864644adb866832a4f8f"
    assert spec(log_freq=1).digest() == spec(log_freq=200).digest()


@pytest.mark.parametrize(
    ("steps", "every"),
    [
        (1, 1),
        (50, 1),
        (300, 6),
        (999, 19),
        (1000, 50),
        (10_000, 200),
        (50_000, 200),
        (500_000, 200),
    ],
)
def test_even_a_short_training_prints_its_loss(steps, every):
    assert training.log_every(steps) == every
    assert spec(log_freq=every).command().count(f"--log_freq={every}") == 1


def test_the_cost_is_the_whole_time_limit_rounded_up_to_a_cent():
    assert training.cost_cap(20, Decimal("0.006667")) == Decimal("0.14")
    assert training.cost_cap(60, Decimal("0.01")) == Decimal("0.60")
    for minutes, price in ((0, "0.01"), (-1, "0.01"), (True, "0.01"), (10, "0"), (10, "NaN")):
        with pytest.raises(ValueError):
            training.cost_cap(minutes, Decimal(price))


def test_the_limit_comes_from_training_yaml(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path))
    assert training.load_limits().max_job_usd == Decimal("5")
    file = paths.config_dir() / "training.yaml"
    file.write_text("max_job_usd: 2.5\n")
    assert training.load_limits().max_job_usd == Decimal("2.5")
    for bad in (
        "max_job_usd: -1\n",
        "max_job_usd: .inf\n",
        "other: 1\n",
        "- 1\n",
        "a: [\n",
        "false\n",
        "0\n",
    ):
        file.write_text(bad)
        with pytest.raises(ValueError, match="training.yaml"):
            training.load_limits()


def camera(height, width, **changes):
    names = ["height", "width", "channels"]
    return {"dtype": "video", "shape": [height, width, 3], "names": names, **changes}


def info(**features):
    base = {
        "action": {"dtype": "float32", "shape": [6]},
        "observation.state": {"dtype": "float32", "shape": [6]},
        "observation.images.front": camera(480, 640),
    }
    base.update(features)
    return {
        "codebase_version": "v3.0",
        "total_episodes": 2,
        "total_frames": 500,
        "features": {k: v for k, v in base.items() if v},
    }


def test_a_normal_recording_can_be_trained():
    assert training.dataset_problems(info()) == []
    two = {"observation.images.wrist": camera(480, 640)}
    assert training.dataset_problems(info(**two)) == []


@pytest.mark.parametrize(
    ("damaged", "word"),
    [
        (info(**{"observation.images.front": None}), "camera"),
        (info(**{"observation.images.w": camera(240, 320)}), "same size"),
        (info(**{"observation.images.front": {"dtype": "video"}}), "observation.images.front"),
        (info(**{"observation.images.front": camera(0, 640)}), "observation.images.front"),
        (info(**{"observation.images.front": camera(480, 640, names=None)}), "images.front"),
        (info(**{"observation.images.front": camera(480, 640, dtype="x")}), "images.front"),
        (info(**{"observation.state": {"dtype": "float32"}}), "observation.state"),
        (info(action={"shape": [6]}), "action"),
        (info(action={"dtype": "float32", "shape": [0]}), "action"),
        ({**info(), "total_frames": "500"}, "empty"),
        ({**info(), "total_episodes": 0}, "empty"),
        (info(**{"observation.state": None}), "observation.state"),
        (info(action=None), "action"),
        ({**info(), "codebase_version": "v2.1"}, "v3.0"),
        ({**info(), "total_frames": 0}, "empty"),
        ({}, "v3.0"),
        ({**info(), "features": []}, "camera"),
        ([], "v3.0"),
    ],
)
def test_datasets_act_cannot_use(damaged, word):
    assert any(word in problem for problem in training.dataset_problems(damaged))


@pytest.fixture
def store(tmp_path):
    return training.RunStore(tmp_path / "training")


def test_a_run_is_written_and_read_back(store):
    run = store.new(spec=spec(), dataset="demo", account="me", flavor="t4-small", minutes=20)
    assert run["state"] == "submitting" and run["output_state"] == "pending"
    assert run["job_id"] is None and run["spec"]["revision"] == COMMIT
    run["state"] = "running"
    store.write(run)
    assert store.get(run["id"])["state"] == "running"
    assert [r["id"] for r in store.list()] == [run["id"]]


def test_a_record_of_an_earlier_version_is_still_read(store):
    run = store.new(spec=spec(), dataset="demo", account="me", flavor="t4-small", minutes=20)
    old = json.loads(json.dumps(run))
    for name in ("price", "started_unix", "environment"):
        del old[name]
    del old["spec"]["log_freq"]
    store.write(old)
    read = store.get(run["id"])
    assert store.unreadable() == [] and read["digest"] == run["digest"]
    assert read["price"] is read["started_unix"] is read["environment"] is None
    assert read["spec"]["log_freq"] == 200  # what LeRobot does when it is not told
    assert store.change(run["id"], state="running")["state"] == "running"


def test_a_record_says_what_the_training_runs_on(store):
    run = store.new(
        spec=spec(), dataset="demo", account="me", flavor="t4-small", minutes=20, price="0.006667"
    )
    assert training.LEROBOT in run["environment"] and run["price"] == "0.006667"
    assert store.get(run["id"]) == run


def test_damaged_and_foreign_files_do_not_break_the_list(store):
    run = store.new(spec=spec(), dataset="demo", account="me", flavor="t4-small", minutes=20)
    (store.folder / "0123456789ab.json").write_text("{")
    (store.folder / "ffffffffffff.json").write_text(json.dumps(run))  # another run's record
    assert [r["id"] for r in store.list()] == [run["id"]]


@pytest.mark.parametrize("run_id", ["../x", "", "ABCDEF012345", "0123456789abc", "none"])
def test_a_run_id_is_never_a_path(store, run_id):
    with pytest.raises(KeyError):
        store.get(run_id)


@pytest.mark.parametrize(
    "damage",
    [
        {"spec": {}},
        {"account": None},
        {"output_state": "x"},
        {"finished_unix": "now"},
        {"started_unix": float("nan")},
        {"price": "a lot"},
        {"url": "javascript:alert(1)"},
        {"job_id": "../x"},
    ],
)
def test_a_record_with_damaged_fields_is_named_and_not_used(store, damage):
    run = store.new(spec=spec(), dataset="demo", account="me", flavor="t4-small", minutes=20)
    bad = {**run, "id": "0123456789ab", **damage}
    (store.folder / "0123456789ab.json").write_text(json.dumps(bad))
    assert [r["id"] for r in store.list()] == [run["id"]]
    assert store.unreadable() == ["0123456789ab.json"]


def test_a_real_dataset_can_be_trained():
    file = Path(__file__).parent / "fixtures" / "lr044_tiny" / "meta" / "info.json"
    assert training.dataset_problems(json.loads(file.read_text())) == []
