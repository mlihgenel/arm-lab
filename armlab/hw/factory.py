"""Build the backends described by a device config."""

from __future__ import annotations

from collections.abc import Iterable

from armlab.config import DeviceConfig
from armlab.hw import lerobot_compat
from armlab.hw.base import ArmBackend, CameraBackend


def build_backends(
    device: DeviceConfig, faults: Iterable[str] = ()
) -> tuple[ArmBackend, ArmBackend, CameraBackend | None]:
    """Return ``(follower, leader, camera)``. Mock devices need no LeRobot."""
    if device.is_sim:
        from armlab.hw.sim import build_sim

        follower, camera = build_sim(device.robot, device.cameras)
        if device.teleop.type == "mock":
            from armlab.hw.mock import MockArm

            # Swinging by itself it would beat the simulated arm against the table.
            leader = MockArm("leader", device.teleop, faults={*faults, "leader_still"})
        else:
            from armlab.hw.lerobot_backend import LeRobotArm

            leader = LeRobotArm("leader", device.teleop, device.calibration_dir)
        return follower, leader, camera
    if device.is_mock:
        from armlab.hw.mock import MockArm, MockCamera

        fault_set = frozenset(faults)
        leader = MockArm("leader", device.teleop, faults=fault_set)
        follower = MockArm("follower", device.robot, faults=fault_set, leader=leader)
        camera = None
        if device.cameras:
            first, *others = device.cameras.items()
            camera = MockCamera(first[1], faults=_camera_faults(first[0], True, fault_set))
            follower.camera = (first[0], camera)
            for key, cam_cfg in others:
                follower.extra_cameras[key] = MockCamera(
                    cam_cfg, faults=_camera_faults(key, False, fault_set)
                )
        return follower, leader, camera

    from armlab.hw.lerobot_backend import LeRobotArm, LeRobotCamera

    follower = LeRobotArm("follower", device.robot, device.calibration_dir, device.cameras)
    leader = LeRobotArm("leader", device.teleop, device.calibration_dir)
    camera = LeRobotCamera(follower, next(iter(device.cameras))) if device.cameras else None
    return follower, leader, camera


def _camera_faults(key: str, primary: bool, faults: frozenset[str]) -> frozenset[str]:
    """What one mock camera does: ``camera_stall`` stops the primary one, ``camera2_stall`` the
    others, ``camera_stall:NAME`` exactly one, and ``camera_open_fails`` the others cannot open."""
    mine: set[str] = set()
    if (
        ("camera_stall" in faults and primary)
        or ("camera2_stall" in faults and not primary)
        or f"camera_stall:{key}" in faults
    ):
        mine.add("camera_stall")
    if "camera_open_fails" in faults and not primary:
        mine.add("open_fails")
    return frozenset(mine)


def build_dataset_factory(device: DeviceConfig, follower: ArmBackend, faults: Iterable[str] = ()):
    """Factory the worker calls on record_start (mock datasets on mock devices). None for a
    simulated arm without a usable LeRobot: everything but recording works then."""
    if device.is_sim and lerobot_compat.problem(lerobot_compat.installed_version()):
        return None
    if device.is_mock:
        from armlab.recording import mock_dataset_factory

        return mock_dataset_factory(
            slow="slow_save" in set(faults),
            cameras={k: (c.height, c.width) for k, c in device.cameras.items()} or None,
        )
    from armlab.recording import lerobot_dataset_factory, preload_lerobot

    def make(path, repo_id, task, fps, *, append=False):
        # a real follower.dev exists once connected; recording needs a connected arm anyway
        robot = follower.dev  # type: ignore[attr-defined]
        build = lerobot_dataset_factory(robot, device.record)
        return build(path, repo_id, task, fps, append=append)

    make.preload = preload_lerobot  # type: ignore[attr-defined]
    return make


def backend_versions(device: DeviceConfig) -> dict[str, str | None]:
    if device.is_mock:
        return {"lerobot": None, "lerobot_commit": None}
    from armlab.hw.lerobot_backend import lerobot_versions

    return lerobot_versions()
