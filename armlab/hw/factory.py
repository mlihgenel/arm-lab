"""Build the backends described by a device config."""

from __future__ import annotations

from collections.abc import Iterable

from armlab.config import DeviceConfig
from armlab.hw.base import ArmBackend, CameraBackend


def build_backends(
    device: DeviceConfig, faults: Iterable[str] = ()
) -> tuple[ArmBackend, ArmBackend, CameraBackend | None]:
    """Return ``(follower, leader, camera)``. Mock devices need no LeRobot."""
    if device.is_mock:
        from armlab.hw.mock import MockArm, MockCamera

        fault_set = frozenset(faults)
        leader = MockArm("leader", device.teleop, faults=fault_set)
        follower = MockArm("follower", device.robot, faults=fault_set, leader=leader)
        camera = None
        if device.cameras:
            first, *others = device.cameras.items()
            camera = MockCamera(first[1], faults=fault_set)
            follower.camera = (first[0], camera)
            # `camera2_stall` stops every camera after the first, as `camera_stall` does the first
            other_faults = fault_set | ({"camera_stall"} if "camera2_stall" in fault_set else set())
            for key, cam_cfg in others:
                follower.extra_cameras[key] = MockCamera(cam_cfg, faults=other_faults)
        return follower, leader, camera

    from armlab.hw.lerobot_backend import LeRobotArm, LeRobotCamera

    follower = LeRobotArm("follower", device.robot, device.calibration_dir, device.cameras)
    leader = LeRobotArm("leader", device.teleop, device.calibration_dir)
    camera = LeRobotCamera(follower, next(iter(device.cameras))) if device.cameras else None
    return follower, leader, camera


def build_dataset_factory(device: DeviceConfig, follower: ArmBackend, faults: Iterable[str] = ()):
    """Factory the worker calls on record_start (mock datasets on mock devices)."""
    if device.is_mock:
        from armlab.recording import mock_dataset_factory

        return mock_dataset_factory(slow="slow_save" in set(faults))
    from armlab.recording import lerobot_dataset_factory

    def make(path, repo_id, task, fps):
        # follower.dev exists once connected; recording needs a connected arm anyway
        robot = follower.dev  # type: ignore[attr-defined]
        return lerobot_dataset_factory(robot, device.record)(path, repo_id, task, fps)

    return make


def backend_versions(device: DeviceConfig) -> dict[str, str | None]:
    if device.is_mock:
        return {"lerobot": None, "lerobot_commit": None}
    from armlab.hw.lerobot_backend import lerobot_versions

    return lerobot_versions()
