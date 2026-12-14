"""Device and safety configuration (docs/configuration.md)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from armlab import paths

# IPv4 loopback only: `armlab stop`, the panel link and the SSH tunnel all reach the agent at
# 127.0.0.1, so an agent on "::1" could not be stopped cleanly (it was killed without parking).
ALLOWED_HOSTS = {"127.0.0.1", "localhost"}
BY_ID_PREFIX = "/dev/serial/by-id/"
# Linux names that change with plug order (two arms can swap): require /dev/serial/by-id/.
UNSTABLE_PORT = re.compile(r"^/dev/tty(ACM|USB)\d+$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ArmConfig(_Strict):
    type: str  # so101_follower | so101_leader | mock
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
    type: str = "opencv"  # opencv | mock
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


class DatasetsConfig(_Strict):
    write_root: str = Field(default_factory=lambda: str(paths.default_datasets_dir()))
    read_roots: list[str] = []


class ServerConfig(_Strict):
    host: str = "127.0.0.1"
    port: int = 8000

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

    @property
    def is_mock(self) -> bool:
        return self.robot.type == "mock" and self.teleop.type == "mock"


class TempThresholds(_Strict):
    warn: float = 65
    stop: float = 70


class VoltageThresholds(_Strict):
    warn: float
    stop: float


class VoltageSafety(_Strict):
    follower: VoltageThresholds
    leader: VoltageThresholds


class SafetyConfig(_Strict):
    estop_mode: Literal["hold", "torque_off"] = "hold"
    joint_margin_deg: float = 3
    temperature_c: TempThresholds = TempThresholds()
    voltage_v: VoltageSafety = VoltageSafety(
        follower=VoltageThresholds(warn=11.0, stop=10.5),
        leader=VoltageThresholds(warn=4.6, stop=4.3),
    )
    # A stop-level reading must repeat this many times in a row (health is read every ~0.5 s)
    confirm_readings: int = 3
    max_temp_rate_c_per_s: float = 15  # faster changes are logged as suspicious readings
    worker_tick_timeout_ms: float = 500
    client_ping_timeout_s: float = 5  # browsers throttle timers in background tabs
    # Smooth moves (normalised units per second; -100..100 is the full joint range)
    approach_speed: float = 40  # teleop start: follower ramps to the leader pose
    approach_max_s: float = 3.0
    rest_speed: float = 30  # rest_go / park
    rest_max_s: float = 4.0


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
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    cfg = DeviceConfig.model_validate(data)
    cfg.calibration_dir = _expand(cfg.calibration_dir)
    cfg.datasets.write_root = _expand(cfg.datasets.write_root) or cfg.datasets.write_root
    cfg.datasets.read_roots = [str(Path(p).expanduser()) for p in cfg.datasets.read_roots]
    return cfg


def load_safety(path: str | Path | None) -> SafetyConfig:
    """Built-in defaults, overridden field by field by ``path`` (if given)."""
    if path is None:
        return SafetyConfig()
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return SafetyConfig.model_validate(data)
