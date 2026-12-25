"""Device and safety configuration (docs/configuration.md)."""

from __future__ import annotations

import importlib.util
import logging
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from armlab import paths

log = logging.getLogger("armlab.config")

# IPv4 loopback only: `armlab stop`, the panel link and the SSH tunnel all reach the agent at
# 127.0.0.1, so an agent on "::1" could not be stopped cleanly (it was killed without parking).
DEFAULT_PORT = 8000  # the agent's port unless the device file or --port says otherwise
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
BY_ID_PREFIX = "/dev/serial/by-id/"
# Linux names that change with plug order (two arms can swap): require /dev/serial/by-id/.
UNSTABLE_PORT = re.compile(r"^/dev/tty(ACM|USB)\d+$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ArmConfig(_Strict):
    type: str  # so101_follower | so101_leader | mock | sim
    id: str
    port: str
    expected_voltage: tuple[float, float]
    max_relative_target: float | None = None
    disable_torque_on_disconnect: bool = True
    # The USB adapter's serial number (`armlab setup` records it). With it, connecting refuses a
    # port that now leads to the other arm (swapped cables), whatever the port is called.
    usb_serial: str | None = None

    @model_validator(mode="after")
    def _port_by_id(self) -> ArmConfig:
        if self.type != "mock" and UNSTABLE_PORT.match(self.port) and not self.usb_serial:
            raise ValueError(
                f"{self.port!r} can change when cables are replugged (the two arms can swap); "
                f"use the stable {BY_ID_PREFIX}... path (ls -l {BY_ID_PREFIX}) or add the "
                "adapter's usb_serial (`armlab setup` does both)"
            )
        lo, hi = self.expected_voltage
        if lo >= hi:
            raise ValueError("expected_voltage must be [low, high] with low < high")
        return self


class CameraConfig(_Strict):
    type: str = "opencv"  # opencv | mock | sim
    path: str
    width: int = 640
    height: int = 480
    fps: int = 30
    fourcc: str | None = None


class LoopConfig(_Strict):
    teleop_hz: float = 60
    record_hz: float = 30
    idle_hz: float = 10
    health_every_n: int = 30


class PreviewConfig(_Strict):
    width: int = 320
    quality: int = 70
    fps: float = Field(30, gt=0)  # normal-mode upper limit; a slower camera sets the pace
    during_recording: Literal["off", "low", "normal"] = "normal"


class RecordConfig(_Strict):
    vcodec: str = "h264"
    batch_encoding_size: int = 1
    image_writer_threads_per_camera: int = 4
    streaming_encode: bool = False


class DatasetsConfig(_Strict):
    write_root: str = Field(default_factory=lambda: str(paths.default_datasets_dir()))
    read_roots: list[str] = []


class ServerConfig(_Strict):
    host: str = "127.0.0.1"
    port: int = Field(DEFAULT_PORT, ge=1, le=65535)  # "0" or 65536.0 are converted, then refused

    @field_validator("host")
    @classmethod
    def _loopback_only(cls, v: str) -> str:
        if v not in ALLOWED_HOSTS:
            raise ValueError(
                f"server.host must be loopback only {sorted(ALLOWED_HOSTS)}, got {v!r}"
            )
        return v

    @field_validator("port", mode="before")
    @classmethod
    def _valid_port(cls, v: object) -> object:
        if isinstance(v, bool):  # YAML `yes` is not port 1
            raise ValueError("server.port must be a number")
        if isinstance(v, int) and not 1 <= v <= 65535:
            raise ValueError(f"server.port must be 1..65535, got {v}")
        return v


class DeviceConfig(_Strict):
    name: str
    robot: ArmConfig
    teleop: ArmConfig
    calibration_dir: str | None = None
    cameras: dict[str, CameraConfig] = {}
    loop: LoopConfig = LoopConfig()
    preview: PreviewConfig = PreviewConfig()
    record: RecordConfig = RecordConfig()
    datasets: DatasetsConfig = DatasetsConfig()
    server: ServerConfig = ServerConfig()

    @model_validator(mode="after")
    def _hz(self) -> DeviceConfig:
        teleop, record = self.loop.teleop_hz, self.loop.record_hz
        if teleop < record:
            raise ValueError("loop.teleop_hz must be >= loop.record_hz")
        # A frame is taken every (teleop_hz / record_hz)th tick and the dataset is labelled with
        # record_hz: both must be whole, or the label would not match the data.
        if (
            record < 1
            or record != int(record)
            or abs(teleop / record - round(teleop / record)) > 1e-6
        ):
            choices = [r for r in range(1, int(teleop) + 1) if (teleop / r) == int(teleop / r)]
            raise ValueError(
                f"loop.record_hz ({record:g}) must be a whole number that divides loop.teleop_hz "
                f"({teleop:g}), for example: {', '.join(map(str, choices[-6:]))}"
            )
        return self

    @model_validator(mode="after")
    def _simulation(self) -> DeviceConfig:
        if self.teleop.type == "sim":
            raise ValueError("teleop.type cannot be sim")
        if self.is_sim:
            if self.robot.port != "sim://follower" or self.robot.usb_serial is not None:
                raise ValueError(
                    "robot.port must be sim://follower and robot.usb_serial must be empty"
                )
            _check_sim_leader(self)
            views = [camera.path for camera in self.cameras.values()]
            if len(set(views)) < len(views):
                raise ValueError("cameras: every simulated camera needs a path of its own")
        for name, camera in self.cameras.items():
            if (camera.type == "sim") != self.is_sim:
                raise ValueError(f"cameras.{name}.type must match the robot's simulation mode")
            if camera.type == "sim" and camera.path not in SIM_CAMERAS:
                raise ValueError(f"cameras.{name}.path must be {' or '.join(SIM_CAMERAS)}")
        return self

    @property
    def is_sim(self) -> bool:
        return self.robot.type == "sim"

    @property
    def is_mock(self) -> bool:
        return self.robot.type == "mock" and self.teleop.type == "mock"


# What a simulated camera can show: the view of the one on the gripper, or the whole table.
SIM_CAMERAS = ("sim://gripper", "sim://scene")


# arm-lab is not on PyPI: a name alone would find nothing, or somebody else's package.
# Not on PyPI: every install command names the repository.
SIM_PACKAGE = '"arm-lab[sim] @ git+https://github.com/mlihgenel/arm-lab.git"'
SIM_INSTALL = f"Install simulation support with pip install {SIM_PACKAGE}."


def sim_available() -> bool:
    """Check the optional package without importing the simulator."""
    return importlib.util.find_spec("mujoco") is not None


def _check_sim_leader(device: DeviceConfig) -> None:
    from armlab.serialports import port_key

    robot, leader = device.robot, device.teleop
    if port_key(robot.port) == port_key(leader.port) or (
        robot.usb_serial and robot.usb_serial == leader.usb_serial
    ):
        raise ValueError(
            "teleop.port or teleop.usb_serial matches the follower; run `armlab setup`"
        )
    if leader.type == "mock":
        return
    if leader.type != "so101_leader" or leader.port.startswith(("sim://", "mock")):
        raise ValueError("teleop.type and teleop.port must identify a real or mock leader")
    if not leader.usb_serial and not leader.port.startswith(BY_ID_PREFIX):
        raise ValueError("teleop.usb_serial or a stable by-id port is required; run `armlab setup`")


def _sim_cameras(cameras: dict[str, dict]) -> dict[str, dict]:
    """The same names, sizes and rates. The first camera is on the gripper and the second sees the
    table, unless only the second one's name says that it is the one on the wrist."""
    names = list(cameras)
    if left := names[len(SIM_CAMERAS) :]:
        log.warning("not simulated: camera %s", ", ".join(map(repr, left)))
    names = names[: len(SIM_CAMERAS)]
    views = list(SIM_CAMERAS)
    on_wrist = [bool(re.search("wrist|gripper|hand", name, re.IGNORECASE)) for name in names]
    if on_wrist == [False, True]:
        views.reverse()
    return {
        name: {**cameras[name], "type": "sim", "path": view}
        for name, view in zip(names, views, strict=False)
    }


def sim_variant(device: DeviceConfig) -> DeviceConfig:
    """Derive an isolated follower profile that records like the device: with its cameras."""
    _check_sim_leader(device)  # compare the original physical ports before replacing the follower
    data = device.model_dump()
    if not device.is_sim:
        data["name"] += "-sim"
        data["robot"].update(type="sim", port="sim://follower", id="sim-follower", usb_serial=None)
        data["cameras"] = _sim_cameras(data["cameras"])
    return DeviceConfig.model_validate(data)


def selected_device(path: str | Path, *, sim: bool = False) -> DeviceConfig:
    device = load_device(path)
    return sim_variant(device) if sim else device


class TempThresholds(_Strict):
    warn: float = Field(65, allow_inf_nan=False)
    stop: float = Field(70, allow_inf_nan=False)

    @model_validator(mode="after")
    def _warn_comes_first(self) -> TempThresholds:
        if self.warn >= self.stop:
            raise ValueError("temperature warn must be below stop")
        return self


class VoltageThresholds(_Strict):
    warn: float = Field(allow_inf_nan=False)
    stop: float = Field(allow_inf_nan=False)

    @model_validator(mode="after")
    def _warn_comes_first(self) -> VoltageThresholds:
        if self.warn <= self.stop:  # the voltage falls: warn is the higher value
            raise ValueError("voltage warn must be above stop")
        return self


class VoltageSafety(_Strict):
    follower: VoltageThresholds
    leader: VoltageThresholds


class SafetyConfig(_Strict):
    estop_mode: Literal["hold", "torque_off"] = "hold"
    joint_margin_deg: float = Field(3, ge=0, le=45)  # a negative margin would widen the limits
    temperature_c: TempThresholds = TempThresholds()
    voltage_v: VoltageSafety = VoltageSafety(
        follower=VoltageThresholds(warn=11.0, stop=10.5),
        leader=VoltageThresholds(warn=4.6, stop=4.3),
    )
    # A stop-level reading must repeat this many times in a row (health is read every ~0.5 s)
    confirm_readings: int = Field(3, ge=1, le=20)
    # faster changes are logged as suspicious readings
    max_temp_rate_c_per_s: float = Field(15, gt=0, allow_inf_nan=False)
    # An upper bound too: a huge value would switch the control-loss E-STOP off.
    worker_tick_timeout_ms: float = Field(500, gt=0, le=10_000)
    client_ping_timeout_s: float = Field(
        5, gt=0, le=600
    )  # browsers throttle timers in background tabs
    # Smooth moves (degrees per second; the gripper runs 0..100)
    approach_speed: float = Field(
        40, gt=0, allow_inf_nan=False
    )  # teleop start: follower ramps to the leader pose
    approach_max_s: float = Field(3.0, gt=0, le=60)
    rest_speed: float = Field(30, gt=0, allow_inf_nan=False)  # rest_go / park
    rest_max_s: float = Field(4.0, gt=0, le=60)
    # A trained model: no joint is sent anywhere faster than this (people move the leader at up
    # to about 140 in recordings).
    policy_max_speed: float = Field(150, gt=0, allow_inf_nan=False)


def port_number(text: str) -> int:
    """argparse type for every --port option: a TCP port, 1..65535."""
    import argparse

    try:
        port = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a port number: {text!r}") from None
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"a port is 1..65535, got {port}")
    return port


def _expand(p: str | None) -> str | None:
    return None if p is None else str(Path(p).expanduser())


def load_device(path: str | Path) -> DeviceConfig:
    return parse_device(Path(path).read_text(encoding="utf-8"), path)


def parse_device(text: str, path: str | Path) -> DeviceConfig:
    """The device of a file whose text is known already; ``path`` is only named in errors."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} is not valid YAML: {exc}") from exc
    cfg = DeviceConfig.model_validate({} if data is None else data)
    cfg.calibration_dir = _expand(cfg.calibration_dir)
    cfg.datasets.write_root = _expand(cfg.datasets.write_root) or cfg.datasets.write_root
    cfg.datasets.read_roots = [str(Path(p).expanduser()) for p in cfg.datasets.read_roots]
    return cfg


def load_safety(path: str | Path | None) -> SafetyConfig:
    """Built-in defaults, overridden field by field by ``path`` (if given)."""
    if path is None:
        return SafetyConfig()
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} is not valid YAML: {exc}") from exc
    return SafetyConfig.model_validate({} if data is None else data)  # [] or false is an error
