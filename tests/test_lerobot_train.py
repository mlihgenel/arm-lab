"""A dataset recorded with LeRobot 0.4 (tests/fixtures/lr044_tiny) trains with the 0.7 line.

Needs LeRobot's training packages (``lerobot[training]``): skipped without them.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from armlab.hw import lerobot_compat

FIXTURE = Path(__file__).parent / "fixtures" / "lr044_tiny"


def test_the_fixture_is_a_complete_0_4_dataset():
    info = json.loads((FIXTURE / "meta" / "info.json").read_text(encoding="utf-8"))
    assert info["codebase_version"] == "v3.0" and info["total_episodes"] == 2
    assert len(list(FIXTURE.glob("data/*/*.parquet"))) == 2
    assert len(list(FIXTURE.glob("videos/*/*/*.mp4"))) == 2


def test_the_0_7_line_trains_on_it(tmp_path):
    line = lerobot_compat.line_for(lerobot_compat.installed_version())
    if line is None or line.name != "0.7":
        pytest.skip("needs LeRobot 0.7")
    pytest.importorskip("accelerate")
    root = tmp_path / "dataset"
    shutil.copytree(FIXTURE, root)
    command = [
        sys.executable,
        "-m",
        "lerobot.scripts.lerobot_train",
        "--dataset.repo_id=local/lr044_tiny",
        f"--dataset.root={root}",
        "--dataset.video_backend=pyav",
        "--policy.type=act",
        "--policy.device=cpu",
        "--policy.push_to_hub=false",
        "--policy.pretrained_backbone_weights=null",  # no download
        "--policy.chunk_size=8",
        "--policy.n_action_steps=8",
        "--steps=2",
        "--batch_size=2",
        "--num_workers=0",
        "--log_freq=1",
        "--save_checkpoint=false",
        "--wandb.enable=false",
        f"--output_dir={tmp_path / 'out'}",
    ]
    done = subprocess.run(command, capture_output=True, text=True, timeout=600)
    output = done.stdout + done.stderr
    print(output[-6000:])
    assert done.returncode == 0, output[-3000:]
    assert "loss:" in output
