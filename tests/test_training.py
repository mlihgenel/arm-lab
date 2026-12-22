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


OLD = dict(parent="me/demo-act-0", parent_revision="b" * 40)


def test_a_scratch_recipe_does_not_mention_another_model():
    command = " ".join(spec().command())
    assert "--config_path" not in command and "--policy.path" not in command


def test_resume_writes_to_a_new_repository():
    recipe = spec(start="resume", base_step=1000, **OLD)
    args = recipe.train_args()
    for option in (
        "--config_path=me/demo-act-0",
        "--resume=true",
        "--policy.repo_id=me/demo-act-1",
        "--policy.private=true",
        "--steps=2000",
        f"--dataset.revision={COMMIT}",
        "--save_checkpoint_to_hub=true",
    ):
        assert args.count(option) == 1, option
    # the kind of model comes from the checkpoint; naming it would reset its settings
    assert not [a for a in args if a.startswith(("--policy.type", "--policy.path"))]


def test_finetune_starts_from_an_exact_commit_of_the_model():
    args = spec(start="finetune", **OLD).train_args()
    assert args.count("--policy.path=me/demo-act-0") == 1
    assert args.count(f"--policy.pretrained_revision={'b' * 40}") == 1
    assert args.count("--policy.repo_id=me/demo-act-1") == 1
    assert not [a for a in args if a.startswith(("--policy.type", "--resume", "--config_path"))]


@pytest.mark.parametrize(
    "changes",
    [
        {"start": "resume"},
        {"start": "resume", "base_step": 1000},
        {"start": "resume", "base_step": 0, **OLD},
        {"start": "resume", "base_step": 2000, **OLD},  # nothing left to do
        {"start": "resume", "base_step": 1000, **OLD, "parent": "me/demo-act-1"},  # its own output
        {"start": "resume", "base_step": 1000, **OLD, "parent_revision": "main"},
        {"start": "resume", "base_step": 1000, **OLD, "parent": "../x"},
        {"start": "finetune"},
        {"start": "finetune", "base_step": 5, **OLD},
        {"start": "scratch", **OLD},
        {"base_step": 5},
        {"start": "other"},
    ],
)
def test_a_start_that_does_not_fit_together_is_refused(changes):
    with pytest.raises(ValidationError):
        spec(**changes)


def test_the_digest_tells_where_a_training_starts():
    resumed = spec(start="resume", base_step=1000, **OLD)
    digests = {
        spec().digest(),
        resumed.digest(),
        spec(start="resume", base_step=500, **OLD).digest(),
        spec(start="finetune", **OLD).digest(),
        spec(start="finetune", **{**OLD, "parent_revision": "c" * 40}).digest(),
    }
    assert len(digests) == 5


def test_a_short_rest_of_a_long_training_prints_its_loss():
    assert training.log_every(100, 50) == 1
    assert training.log_every(12_000, 10_000) == 50
    assert training.log_every(60_000, 50_000) == 200


def saved(step, *missing):
    return {f"checkpoints/{step}/{n}" for n in training.CHECKPOINT_FILES if n not in missing}


def test_the_checkpoint_that_lerobot_would_take():
    assert training.latest_checkpoint(["config.json", "checkpoints/last"]) is None
    names = saved("009000") | saved("010000") | {"checkpoints/notes/x", "model.safetensors"}
    assert training.latest_checkpoint(names) == ("checkpoints/010000", 10_000, [])
    # LeRobot takes the newest one even when it is not complete
    lost = "training_state/optimizer_state.safetensors"
    newest = training.latest_checkpoint(names | saved("011000", lost))
    assert newest == ("checkpoints/011000", 11_000, [lost])


def test_the_files_that_a_processor_names():
    steps = [
        {"registry_name": "x", "state_file": None},
        {"class": "a.B", "state_file": "a.safetensors"},
    ]
    assert training.processor_states({"steps": steps}) == ["a.safetensors"]
    for odd in ({}, {"steps": 5}, {"steps": ["x"]}, {"steps": [{"state_file": 5}]}, []):
        assert training.processor_states(odd) is None


def test_a_state_of_the_surroundings_needs_a_shape():
    data = info()
    data["features"]["observation.environment_state"] = {}
    (problem,) = training.dataset_problems(data)
    assert "observation.environment_state" in problem
    good = {"dtype": "float32", "shape": [3]}
    data["features"]["observation.environment_state"] = good
    assert training.dataset_problems(data) == []


def model_config(**changes):
    values = {
        "type": "act",
        "input_features": {
            "observation.state": {"type": "STATE", "shape": [6]},
            "observation.images.front": {"type": "VISUAL", "shape": [3, 480, 640]},
        },
        "output_features": {"action": {"type": "ACTION", "shape": [6]}},
    }
    return {**values, **changes}


def recording(**changes):
    names = ["height", "width", "channels"]
    features = {
        "action": {"dtype": "float32", "shape": [6]},
        "observation.state": {"dtype": "float32", "shape": [6]},
        "observation.images.front": {"dtype": "video", "shape": [480, 640, 3], "names": names},
        "timestamp": {"dtype": "float32", "shape": [1], "names": None},
    }
    features.update(changes)
    return {"features": {k: v for k, v in features.items() if v is not None}}


def camera(*shape):
    return {"dtype": "video", "shape": list(shape), "names": ["height", "width", "channels"]}


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"observation.images.front": camera(720, 1280, 3)}, ["front", "640x480", "1280x720"]),
        ({"observation.images.top": camera(480, 640, 3)}, ["top"]),
        ({"observation.images.front": None}, ["front"]),
        ({"action": {"dtype": "float32", "shape": [12]}}, ["action", "6", "12"]),
        ({"observation.state": {"dtype": "float32", "shape": [7]}}, ["observation.state", "7"]),
    ],
    ids=["size", "more", "fewer", "action", "state"],
)
def test_data_that_a_model_was_not_made_for(changes, words):
    assert training.model_problems(model_config(), recording()) == []
    (problem,) = training.model_problems(model_config(), recording(**changes))
    for word in words:
        assert word in problem


@pytest.mark.parametrize(
    "config",
    [{}, [], None, model_config(type="smolvla"), model_config(input_features=None),
     model_config(output_features={"action": {"shape": "x"}}), model_config(use_peft=True)],
)  # fmt: skip
def test_a_model_that_cannot_be_trained_further(config):
    assert training.model_problems(config, recording())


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
