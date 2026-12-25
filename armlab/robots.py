"""What the software knows about each kind of robot: joints, units, 3D model, abilities.

Only the SO-101 for now. The panel reads this through ``GET /api/robot`` instead of having joint
names of its own. No heavy imports: the route answers without MuJoCo or LeRobot.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

JointUnit = Literal["deg", "percent", "m_s", "deg_s"]
JointGroup = Literal["arm", "gripper", "base"]


@dataclass(frozen=True)
class JointSpec:
    name: str
    title: str
    group: JointGroup = "arm"
    unit: JointUnit = "deg"


@dataclass(frozen=True)
class RobotSpec:
    kind: str
    title: str
    joints: tuple[JointSpec, ...]
    model3d: str | None  # served by the agent
    can: frozenset[str]  # "teleop_leader", "record", "policy", "sim", "calibrate", "rest"

    @property
    def names(self) -> tuple[str, ...]:
        """The joints in the order of the motors, of an action and of a recorded frame."""
        return tuple(joint.name for joint in self.joints)


SO101 = RobotSpec(
    kind="so101",
    title="SO-101",
    joints=(
        JointSpec("shoulder_pan", "Shoulder pan"),
        JointSpec("shoulder_lift", "Shoulder lift"),
        JointSpec("elbow_flex", "Elbow flex"),
        JointSpec("wrist_flex", "Wrist flex"),
        JointSpec("wrist_roll", "Wrist roll"),
        JointSpec("gripper", "Gripper", group="gripper", unit="percent"),
    ),
    model3d="/static/assets/so101/so101.json",
    can=frozenset({"teleop_leader", "record", "policy", "sim", "calibrate", "rest"}),
)
