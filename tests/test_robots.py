"""What the panel learns about the robot (armlab/robots.py)."""

import ast
import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

import armlab
from armlab.hw.base import JOINTS
from armlab.robots import SO101
from armlab.web.app import STATIC_DIR, create_app
from tests.test_web_app import FakeWorker


def test_the_joints_keep_their_names_and_their_order():
    """Datasets, models and calibration files that exist hold them like this."""
    assert JOINTS == SO101.names
    assert " ".join(JOINTS) == (
        "shoulder_pan shoulder_lift elbow_flex wrist_flex wrist_roll gripper"
    )


def _texts(nodes) -> list[str]:
    return [n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def test_the_list_of_joints_is_written_once():
    """Others take it from the robot. A table with a value for each joint is not such a list, but
    one that leaves a joint out, or puts them in another order, is a mistake."""
    names = list(SO101.names)
    package = Path(armlab.__file__).parent
    lists, tables = [], []
    for path in sorted(package.rglob("*.py")):
        if path.name == "robots.py":
            continue
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            place = f"{path.relative_to(package)}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.Tuple | ast.List | ast.Set):
                if len(set(_texts(node.elts)) & set(names)) > 1:
                    lists.append(place)
            elif isinstance(node, ast.Dict):
                keys = _texts(node.keys)
                if len(set(keys) & set(names)) > 3 and keys != names:
                    tables.append(place)
    assert (lists, tables) == ([], [])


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
