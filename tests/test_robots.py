"""What the panel learns about the robot (armlab/robots.py)."""

import json
import subprocess
import sys

from fastapi.testclient import TestClient

from armlab.hw.base import JOINTS
from armlab.robots import SO101
from armlab.web.app import STATIC_DIR, create_app
from tests.test_web_app import FakeWorker


def test_the_joints_are_the_ones_the_hardware_uses():
    assert [joint.name for joint in SO101.joints] == list(JOINTS)


def test_the_3d_model_has_every_joint():
    assert SO101.model3d is not None
    model = json.loads((STATIC_DIR / SO101.model3d.removeprefix("/static/")).read_text("utf-8"))
    for arm in model["arms"].values():
        moving = {joint["name"] for joint in arm["joints"] if joint["type"] != "fixed"}
        assert moving == {joint.name for joint in SO101.joints}


def test_the_route_describes_the_robot():
    with TestClient(create_app(FakeWorker(), sessions=None), base_url="http://localhost") as client:
        robot = client.get("/api/robot").json()
    assert robot["kind"] == "so101" and robot["title"] == "SO-101"
    assert [joint["name"] for joint in robot["joints"]] == list(JOINTS)
    assert robot["joints"][-1] == {
        "name": "gripper",
        "title": "Gripper",
        "group": "gripper",
        "unit": "percent",
    }
    assert "teleop_leader" in robot["can"] and robot["can"] == sorted(robot["can"])


def test_the_route_needs_no_heavy_package():
    code = (
        "import sys, armlab.robots;"
        "print([m for m in ('mujoco', 'lerobot', 'torch', 'cv2', 'numpy') if m in sys.modules])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"
