"""Camera choices in `armlab setup`: parsed and checked by name, nothing is ever opened."""

from __future__ import annotations

import argparse
import sys

import pytest

from armlab import camerasetup, paths
from armlab.camerasetup import CameraDraft, CameraSetupError
from armlab.cli import setup as setup_cmd
from armlab.config import load_device

REAL_CAMERA_LINKS = setup_cmd._camera_links  # the fixture below replaces the module's own


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.setattr(setup_cmd, "cameras", lambda: [])
    monkeypatch.setattr(setup_cmd, "_camera_links", lambda: {})
    return tmp_path


def args(**kw):
    base = dict(
        name="bench", follower_port="/dev/serial/by-id/usb-F",
        leader_port="/dev/serial/by-id/usb-L", follower_id="f", leader_id="l",
        calibration_dir=None, camera=None, force=True, yes=True,
        camera_size="640x480", camera_fps=30,
    )  # fmt: skip
    return argparse.Namespace(**{**base, **kw})


@pytest.mark.parametrize(
    ("spec", "first", "expected"),
    [
        ("0", True, CameraDraft("front", "0")),
        ("/dev/v4l/by-id/usb-X-video-index0", True,
         CameraDraft("front", "/dev/v4l/by-id/usb-X-video-index0")),
        ("wrist=1", False, CameraDraft("wrist", "1")),
        ("front=/dev/video0", True, CameraDraft("front", "/dev/video0")),
    ],
)  # fmt: skip
def test_camera_specs(spec, first, expected):
    assert camerasetup.parse_camera(spec, first=first) == expected


@pytest.mark.parametrize(
    ("spec", "first", "why"),
    [
        ("1", False, "name the other cameras"),
        ("Wrist=1", True, "not a camera name"),
        ("1wrist=1", True, "not a camera name"),
        ("a b=1", True, "not a camera name"),
        ("wrist=", True, "needs a path"),
        ("wrist=none", True, "needs a path"),
        ("-oProxyCommand=x", True, "not a camera name"),
        ("wrist=-1", True, "not a camera path"),
        ("a" * 40 + "=0", True, "not a camera name"),
    ],
)
def test_bad_camera_specs_are_refused(spec, first, why):
    with pytest.raises(CameraSetupError, match=why):
        camerasetup.parse_camera(spec, first=first)


@pytest.mark.parametrize("fps", [0, 121, -5])
def test_fps_is_bounded(fps):
    with pytest.raises(CameraSetupError, match="frames per second"):
        camerasetup.parse_camera("0", first=True, fps=fps)


@pytest.mark.parametrize(("text", "size"), [("640x480", (640, 480)), (" 1280X720 ", (1280, 720))])
def test_sizes(text, size):
    assert camerasetup.parse_size(text) == size


@pytest.mark.parametrize("text", ["640", "0x480", "99999x480", "640x", "ax480"])
def test_bad_sizes(text):
    with pytest.raises(CameraSetupError):
        camerasetup.parse_size(text)


def test_validate_refuses_duplicates_and_aliases(tmp_path):
    real = tmp_path / "video0"
    real.write_text("")
    link = tmp_path / "by-id-link"
    link.symlink_to(real)
    camerasetup.validate([CameraDraft("front", "0"), CameraDraft("wrist", "1")])
    with pytest.raises(CameraSetupError, match="two cameras are called 'front'"):
        camerasetup.validate([CameraDraft("front", "0"), CameraDraft("front", "1")])
    with pytest.raises(CameraSetupError, match="same camera"):
        camerasetup.validate([CameraDraft("front", "0"), CameraDraft("wrist", "0")])
    with pytest.raises(CameraSetupError, match="same camera"):
        camerasetup.validate([CameraDraft("front", str(real)), CameraDraft("wrist", str(link))])
    with pytest.raises(CameraSetupError, match="at most"):
        camerasetup.validate([CameraDraft(f"c{i}", str(i)) for i in range(7)])


def test_stable_paths_replace_plain_video_numbers():
    links = {
        "/dev/v4l/by-path/pci-0:1-video-index0": "/dev/video2",
        "/dev/v4l/by-id/usb-X-video-index0": "/dev/video2",
        "/dev/v4l/by-id/usb-Y-video-index0": "/dev/video4",
    }
    assert camerasetup.stable_path("/dev/video2", links) == "/dev/v4l/by-id/usb-X-video-index0"
    assert camerasetup.stable_path("/dev/video9", links) is None
    assert camerasetup.stable_path("0", links) is None  # an index stays an index
    assert camerasetup.stable_path("/dev/v4l/by-id/usb-X-video-index0", links) is None


def test_setup_writes_several_named_cameras_with_the_chosen_size(cfg):
    assert (
        setup_cmd.run(args(camera=["front=0", "wrist=1"], camera_size="1280x720", camera_fps=15))
        == 0
    )
    device = load_device(paths.devices_dir() / "bench.yaml")
    assert list(device.cameras) == ["front", "wrist"]  # the first one is the primary camera
    assert (device.cameras["wrist"].width, device.cameras["wrist"].height) == (1280, 720)
    assert device.cameras["wrist"].fps == 15


def test_a_plain_camera_value_still_means_one_camera_called_front(cfg):
    assert setup_cmd.run(args(camera="0")) == 0
    assert list(load_device(paths.devices_dir() / "bench.yaml").cameras) == ["front"]
    assert setup_cmd.run(args(camera=["none"])) == 0
    assert load_device(paths.devices_dir() / "bench.yaml").cameras == {}


def test_a_refused_camera_choice_keeps_the_existing_device_file(cfg, capsys):
    assert setup_cmd.run(args(camera=["front=0"])) == 0
    path = paths.devices_dir() / "bench.yaml"
    before = path.read_bytes()
    assert setup_cmd.run(args(camera=["front=0", "wrist=0"])) == 1  # one camera twice
    assert "same camera" in capsys.readouterr().err
    assert setup_cmd.run(args(camera=["front=0", "front=1"])) == 1
    assert setup_cmd.run(args(camera=["front=0", "1"])) == 1  # an unnamed second camera
    assert path.read_bytes() == before and not path.with_suffix(".yaml.tmp").exists()


def test_the_interactive_setup_asks_for_more_cameras(cfg):
    answers = iter(["0", "wrist=1", "side=2", ""])  # first camera, two more, finish
    assert setup_cmd.run(args(camera=None, yes=False), ask=lambda _q: next(answers)) == 0
    assert list(load_device(paths.devices_dir() / "bench.yaml").cameras) == [
        "front",
        "wrist",
        "side",
    ]


def test_setup_never_opens_a_camera(cfg, monkeypatch):
    """A camera is opened by the panel when a preview or a recording asks for it: that is what
    triggers the macOS and Windows permission prompt, so setup must not."""
    monkeypatch.setitem(sys.modules, "cv2", None)  # importing OpenCV would now fail
    monkeypatch.setitem(sys.modules, "lerobot", None)
    assert setup_cmd.run(args(camera=["front=0", "wrist=1"])) == 0


def test_a_plain_video_number_is_replaced_by_its_stable_link(cfg, monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(
        setup_cmd, "_camera_links", lambda: {"/dev/v4l/by-id/usb-X-video-index0": "/dev/video2"}
    )
    assert setup_cmd.run(args(camera=["front=/dev/video2"])) == 0
    device = load_device(paths.devices_dir() / "bench.yaml")
    assert device.cameras["front"].path == "/dev/v4l/by-id/usb-X-video-index0"
    assert "can change between reboots" in capsys.readouterr().out


@pytest.mark.parametrize(("typed", "stored"), [("00", "0"), ("007", "7"), ("12", "12")])
def test_an_index_is_stored_as_one_plain_integer(typed, stored):
    assert camerasetup.parse_camera(typed, first=True).path == stored
    assert camerasetup.normalise_path(typed) == stored


@pytest.mark.parametrize("spelled", ["²", "٣", "１", "1 2"])
def test_only_ascii_digits_make_an_index(spelled):
    """`str.isdigit()` accepts these, `int()` of the backend does not (or means something else)."""
    draft = camerasetup.parse_camera(f"front={spelled}", first=True)
    assert camerasetup.INDEX_RE.fullmatch(draft.path) is None  # kept as a path, never an index


def test_the_same_camera_by_index_or_by_path_is_found_on_linux():
    one = [CameraDraft("front", "0"), CameraDraft("wrist", "/dev/video0")]
    with pytest.raises(CameraSetupError, match="same camera"):
        camerasetup.validate(one, linux=True)
    camerasetup.validate(one, linux=False)  # elsewhere an index is not a path
    camerasetup.validate([CameraDraft("front", "0"), CameraDraft("wrist", "1")], linux=True)
    with pytest.raises(CameraSetupError, match="same camera"):
        camerasetup.validate([CameraDraft("a", "0"), CameraDraft("b", "0")], linux=False)


def test_a_path_that_is_not_what_the_terminal_would_have_written_is_refused():
    with pytest.raises(CameraSetupError, match="leading zeros"):
        camerasetup.validate([CameraDraft("front", "00")])
    with pytest.raises(CameraSetupError, match="camera name"):
        camerasetup.validate([CameraDraft("Front", "0")])
    with pytest.raises(CameraSetupError, match="frames per second"):
        camerasetup.validate([CameraDraft("front", "0", fps=0)])
    with pytest.raises(CameraSetupError, match="camera size"):
        camerasetup.validate([CameraDraft("front", "0", width=0)])


@pytest.mark.parametrize("name", ["yes", "on", "true", "no", "off", "null", "y", "n"])
def test_names_that_yaml_reads_as_something_else_stay_text(cfg, name):
    assert setup_cmd.run(args(camera=[f"{name}=0", "wrist=1"])) == 0
    device = load_device(paths.devices_dir() / "bench.yaml")
    assert list(device.cameras) == [name, "wrist"]


def test_a_path_with_yaml_syntax_in_it_stays_one_value(cfg, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    odd = "/dev/v4l/by-id/usb-A:B #c; 'q' \"d\"-video-index0"
    assert setup_cmd.run(args(camera=[f"front={odd}"])) == 0
    assert load_device(paths.devices_dir() / "bench.yaml").cameras["front"].path == odd


def test_zero_frames_per_second_is_refused_not_turned_into_30(cfg, capsys):
    assert setup_cmd.run(args(camera=["front=0"], camera_fps=0)) == 1
    assert "frames per second" in capsys.readouterr().err


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_off_linux_a_camera_is_an_index_and_linux_links_are_not_used(cfg, monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    assert REAL_CAMERA_LINKS() == {}  # the by-id folders are not even looked at
    assert setup_cmd.cameras() == []
    assert setup_cmd.run(args(camera=["front=/dev/video0"])) == 1
    assert setup_cmd.run(args(camera=["front=0"])) == 0


def test_on_linux_without_a_stable_link_the_video_number_is_kept(cfg, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert setup_cmd.run(args(camera=["front=/dev/video7"])) == 0
    assert load_device(paths.devices_dir() / "bench.yaml").cameras["front"].path == "/dev/video7"
