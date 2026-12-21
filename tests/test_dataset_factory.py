"""The factory a real device hands the worker. Only mock devices are built in the other tests,
which is how a missing ``append`` argument stopped every recording on a real arm."""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from armlab import recording
from armlab.config import load_device
from armlab.hw.factory import build_dataset_factory
from armlab.paths import BUILTIN_DEVICES


def real_device():
    """The mock device file with real arm types: nothing is opened, only the branch differs."""
    device = load_device(BUILTIN_DEVICES / "mock.yaml")
    return device.model_copy(
        update={
            "robot": device.robot.model_copy(update={"type": "so101_follower"}),
            "teleop": device.teleop.model_copy(update={"type": "so101_leader"}),
        }
    )


@pytest.mark.parametrize("append", [False, True])
def test_the_real_factory_passes_append_on_to_lerobot(monkeypatch, tmp_path, append):
    seen = {}

    def fake_lerobot_factory(robot, cfg):
        def make(path, repo_id, task, fps, *, append=False):
            seen.update(robot=robot, append=append, fps=fps)
            return "dataset"

        return make

    monkeypatch.setattr(recording, "lerobot_dataset_factory", fake_lerobot_factory)
    device = real_device()
    assert not device.is_mock
    factory = build_dataset_factory(device, SimpleNamespace(dev="the robot"))
    # called exactly the way the worker calls it
    assert factory(tmp_path / "d", "local/d", "task", 30, append=append) == "dataset"
    assert seen == {"robot": "the robot", "append": append, "fps": 30}


@pytest.mark.parametrize("kind", ["real", "mock"])
def test_every_factory_has_the_signature_the_worker_uses(kind):
    device = real_device() if kind == "real" else load_device(BUILTIN_DEVICES / "mock.yaml")
    factory = build_dataset_factory(device, SimpleNamespace(dev=None))
    expected = inspect.signature(recording.DatasetFactory.__call__).parameters
    got = inspect.signature(factory).parameters
    assert list(got) == [name for name in expected if name != "self"]
    assert got["append"].kind is inspect.Parameter.KEYWORD_ONLY


def test_streaming_encode_config_defaults_to_false_and_reaches_the_backend(monkeypatch, tmp_path):
    from armlab.config import RecordConfig

    assert RecordConfig().streaming_encode is False
    seen = []

    def backend(*args, **kwargs):
        seen.append(kwargs["streaming_encode"])

    monkeypatch.setattr(recording, "LeRobotDatasetBackend", backend)
    for enabled in (False, True):
        cfg = RecordConfig(streaming_encode=enabled)
        factory = recording.lerobot_dataset_factory(object(), cfg)
        factory(tmp_path / "recording", "local/data", "task", 30)
    assert seen == [False, True]


def test_only_a_real_device_has_libraries_to_preload():
    real = build_dataset_factory(real_device(), SimpleNamespace(dev=None))
    assert real.preload is recording.preload_lerobot
    mock = build_dataset_factory(load_device(BUILTIN_DEVICES / "mock.yaml"), SimpleNamespace())
    assert getattr(mock, "preload", None) is None
