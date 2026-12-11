"""Write tests/fixtures/lr044_tiny: a small dataset recorded by arm-lab with LeRobot 0.4.

Run it in a Python 3.10 environment with LeRobot 0.4.x:
    python scripts/make-lr044-fixture.py
The 0.7 line trains on it in CI (tests/test_lerobot_train.py), because the robot computer may
record with 0.4 while training happens with 0.7.
"""

import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from armlab.hw import lerobot_compat  # noqa: E402
from armlab.hw.base import JOINTS  # noqa: E402
from armlab.recording import LeRobotDatasetBackend  # noqa: E402

SHAPE = (64, 96, 3)
EPISODES, FRAMES = 2, 12


def main() -> None:
    version = lerobot_compat.installed_version()
    assert lerobot_compat.line_for(version).name == "0.4", f"needs LeRobot 0.4, found {version}"
    target = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "lr044_tiny"
    shutil.rmtree(target, ignore_errors=True)
    robot = SimpleNamespace(
        name="so101_follower",
        action_features={f"{j}.pos": float for j in JOINTS},
        observation_features={**{f"{j}.pos": float for j in JOINTS}, "front": SHAPE},
        cameras={"front": object()},
    )
    backend = LeRobotDatasetBackend(
        robot, target, "local/lr044_tiny", "pick the cube", 30,
        vcodec="h264", batch_encoding_size=1, image_writer_threads_per_camera=1,
    )  # fmt: skip
    random = np.random.default_rng(0)
    for episode in range(EPISODES):
        for frame in range(FRAMES):
            image = np.full(SHAPE, 20 * frame + 5, dtype=np.uint8)
            image[:, : 8 * (episode + 1)] = 200
            observation = {f"{j}.pos": float(random.uniform(-40, 40)) for j in JOINTS}
            action = {j: float(random.uniform(-40, 40)) for j in JOINTS}
            backend.add_frame({**observation, "front": image}, action)
        backend.save_episode()
    backend.close()
    shutil.rmtree(target / "images", ignore_errors=True)
    (target / "meta" / "armlab-info.json").unlink()
    print(f"wrote {target} with LeRobot {version}")


if __name__ == "__main__":
    main()
