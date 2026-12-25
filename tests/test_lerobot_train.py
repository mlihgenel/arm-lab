"""A dataset recorded with LeRobot 0.4 (tests/fixtures/lr044_tiny, made by
scripts/make-lr044-fixture.py) trains with the 0.7 line.

Needs LeRobot's training packages (``lerobot[training]``): skipped without them.
"""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from armlab import trainmetrics
from armlab.hw import lerobot_compat
from armlab.training import (
    PROCESSOR_FILES,
    TrainSpec,
    latest_checkpoint,
    model_problems,
    origin_problems,
    processor_states,
)

FIXTURE = Path(__file__).parent / "fixtures" / "lr044_tiny"


def test_the_fixture_is_a_complete_0_4_dataset():
    info = json.loads((FIXTURE / "meta" / "info.json").read_text(encoding="utf-8"))
    assert info["codebase_version"] == "v3.0" and info["total_episodes"] == 2
    assert len(list(FIXTURE.glob("data/*/*.parquet"))) == 2
    assert len(list(FIXTURE.glob("videos/*/*/*.mp4"))) == 2


@pytest.fixture
def root(tmp_path):
    line = lerobot_compat.line_for(lerobot_compat.installed_version())
    if line is None or line.name != "0.7":
        pytest.skip("needs LeRobot 0.7")
    pytest.importorskip("accelerate")
    root = tmp_path / "dataset"
    shutil.copytree(FIXTURE, root)
    return root


def recipe(**changes):
    values = dict(dataset="local/lr044_tiny", revision="a" * 40, output="local/out", steps=2)
    return TrainSpec(**{**values, "batch_size": 2, "log_freq": 1, **changes})


def training(spec, root, out, *more):
    """The options of a real training, except what needs a GPU or the Hub."""
    without = ("--dataset.revision", "--policy.device", "--policy.push_to_hub", "--policy.repo_id",
               "--policy.private", "--policy.pretrained_revision", "--save_checkpoint_to_hub",
               "--config_path", "--policy.path")  # fmt: skip
    kept = [a for a in spec.train_args() if a.split("=")[0] not in without]
    command = [
        sys.executable,
        "-m",
        "lerobot.scripts.lerobot_train",
        *kept,
        f"--dataset.root={root}",
        "--policy.device=cpu",
        "--policy.push_to_hub=false",
        "--num_workers=0",
        f"--output_dir={out}",
        *more,
    ]
    return subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def finish(process, spec):
    """The steps whose losses the log shows, read as those of a paid training are."""
    output, _ = process.communicate(timeout=600)
    print(output[-6000:])
    assert process.returncode == 0, output[-3000:]
    lines = output.split("\n")
    points = trainmetrics.parse(
        lines, steps=spec.steps, base_step=spec.base_step, log_freq=spec.log_freq
    )
    assert all(p["loss"] is not None for p in points)
    return [p["step"] for p in points]


def contents(folder):
    files = [f for f in folder.rglob("*") if f.is_file()]
    return {str(f.relative_to(folder)): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}


def test_a_model_is_trained_continued_and_trained_on_other_data(root, tmp_path):
    first = recipe()
    small = ("--policy.pretrained_backbone_weights=null",  # no download
             "--policy.chunk_size=8", "--policy.n_action_steps=8")  # fmt: skip
    out = tmp_path / "first"
    assert finish(training(first, root, out, *small), first) == [1, 2]
    saved = out / "checkpoints" / "000002"
    before = contents(saved)
    names = [f"checkpoints/000002/{name}" for name in before]
    assert latest_checkpoint(names) == (
        "checkpoints/000002",
        2,
        [],
    )  # all that a resume asks for is written
    model = saved / "pretrained_model"
    config = json.loads((model / "config.json").read_text(encoding="utf-8"))
    info = json.loads((root / "meta" / "info.json").read_text(encoding="utf-8"))
    assert model_problems(config, info) == []
    for name in PROCESSOR_FILES:  # and what these name, which a training loads too
        states = processor_states(json.loads((model / name).read_text(encoding="utf-8")))
        assert states and all((model / state).is_file() for state in states)
    trained = json.loads((model / "train_config.json").read_text(encoding="utf-8"))
    # `training` leaves the commit out: there is none for a local folder
    assert origin_problems(trained, first.model_dump()) == ["data commit"]

    old = dict(parent="local/old", parent_revision="b" * 40)
    more = recipe(start="resume", base_step=2, steps=4, **old)
    other = recipe(start="finetune", **old)
    resumed = training(
        more, root, tmp_path / "more", f"--config_path={model / 'train_config.json'}"
    )
    tuned = training(other, root, tmp_path / "other", f"--policy.path={model}")
    assert finish(resumed, more) == [3, 4]
    assert finish(tuned, other) == [1, 2]

    step = tmp_path / "more/checkpoints/000004/training_state/training_step.json"
    assert json.loads(step.read_text(encoding="utf-8"))["step"] == 4
    for name, last in (("more", "000004"), ("other", "000002")):
        weights = tmp_path / name / "checkpoints" / last / "pretrained_model" / "model.safetensors"
        assert (
            hashlib.sha256(weights.read_bytes()).hexdigest()
            != (before["pretrained_model/model.safetensors"])
        )
    assert contents(saved) == before
