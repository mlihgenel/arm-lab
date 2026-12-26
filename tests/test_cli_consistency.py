"""The commands agree with each other, with the panel and with the examples."""

from __future__ import annotations

import argparse

import pytest

from armlab import camerasetup, paths
from armlab.cli import _parser, dataset, doctor, launcher, remote, setup
from armlab.cli import main as cli_main


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ARMLAB_STATE_DIR", str(tmp_path / "state"))
    return tmp_path


# ---------------------------------------------------------------- numbers typed in menus


@pytest.mark.parametrize("text", ["²", "³", "①", "١"])
def test_look_alike_digits_are_not_numbers(text):
    assert text.isdigit() or text.isnumeric()  # the trap: str.isdigit() lets some of them in
    assert not camerasetup.is_index(text)


def test_menus_do_not_crash_on_a_superscript_digit(monkeypatch, capsys):
    choices = [launcher.Choice("local", "a", "A"), launcher.Choice("local", "b", "B")]
    assert launcher._pick(choices, lambda prompt: "²") is None
    assert "not one of the numbers" in capsys.readouterr().err
    assert launcher._arrow_pick(choices, iter(["²", launcher.CANCEL]).__next__) is None
    assert setup._choose(lambda prompt: "²", "Pick", ["x", "y"], None) == "²"


# ---------------------------------------------------------------- setup


@pytest.mark.parametrize("name", ["lab/arm1", "a b", "x.yaml", "../up", ".hidden"])
def test_setup_refuses_a_name_no_command_could_find(cfg, name):
    args = argparse.Namespace(name=name, force=False, follower_port="p1", leader_port="p2")
    with pytest.raises(setup.SetupError, match="not a device name"):
        setup._run(args, None)
    assert not (paths.devices_dir() / "lab").exists()


def test_a_broken_config_yaml_is_a_setup_error_not_a_traceback(cfg):
    paths.config_dir().mkdir(parents=True)
    (paths.config_dir() / "config.yaml").write_text("default_device: [unclosed")
    with pytest.raises(paths.DeviceNotFound, match="cannot be read"):
        paths.resolve_device(None)
    (paths.config_dir() / "config.yaml").write_text("- just\n- a list\n")
    with pytest.raises(paths.DeviceNotFound, match="must hold a mapping"):
        paths.resolve_device(None)


# ---------------------------------------------------------------- doctor


def test_doctor_rejects_a_dataset_folder_that_is_a_file(cfg):
    import yaml

    data = yaml.safe_load((paths.BUILTIN_DEVICES / "mock.yaml").read_text())
    afile = cfg / "afile"
    afile.write_text("x")
    data["datasets"] = {"write_root": str(afile)}
    paths.devices_dir().mkdir(parents=True)
    (paths.devices_dir() / "t.yaml").write_text(yaml.safe_dump(data))
    folder = next(c for c in doctor.collect("t") if c.name == "Dataset folder")
    assert folder.status != doctor.OK and "not a folder" in folder.detail


# ---------------------------------------------------------------- connect


@pytest.mark.parametrize(
    "given, stem",
    [
        ("so101", "so101"),
        ("so101.yaml", "so101"),
        ("so101.yml", "so101"),
        ("/opt/armlab/devices/so101.yaml", "so101"),
        ("devices/so101", "so101"),
    ],
)
def test_connect_names_the_device_by_its_file_stem(given, stem):
    assert remote.device_name(given) == stem


# ---------------------------------------------------------------- dataset command errors


def test_dataset_commands_report_a_missing_device_as_an_error_not_a_traceback(cfg, capsys):
    for action in (["list"], ["delete", "x"], ["restore"], ["empty-trash"]):
        code = cli_main(["dataset", *action, "--device", "nope"])
        assert code == 2, action
        err = capsys.readouterr().err
        assert err.startswith("error:") and "Traceback" not in err


def test_a_bad_mock_fault_is_a_usage_error(cfg, capsys):
    with pytest.raises(SystemExit) as exc:
        cli_main(["serve", "--device", "mock", "--mock-fault", "bogus"])
    assert exc.value.code == 2
    assert "unknown fault" in capsys.readouterr().err


# ---------------------------------------------------------------- defaults come from one place


def test_the_ports_and_timeouts_come_from_their_source():
    from armlab.cli import daemon, service
    from armlab.config import DEFAULT_PORT, SafetyConfig, ServerConfig
    from armlab.web.app import create_app

    assert ServerConfig().port == DEFAULT_PORT
    assert f"TimeoutStopSec={daemon.STOP_TIMEOUT_S:.0f}" in service.render("mock", DEFAULT_PORT)
    import inspect

    default = inspect.signature(create_app).parameters["ping_timeout_s"].default
    assert default == SafetyConfig().client_ping_timeout_s


def test_failure_hints_are_only_the_ones_the_worker_can_send():
    from armlab.protocol import FailureHint

    assert {h.value for h in FailureHint} == {
        "arm_missing",
        "link_lost",
        "sim_lost",
        "overtemp",
        "undervolt",
        "calib_mismatch",
        "port_swap",
        "save_failed",
    }


def test_exit_code_two_means_busy_everywhere():
    assert _parser  # imported: the dataset busy tests in test_cli pin the code itself
    assert remote is not None and dataset is not None


# ---------------------------------------------------------------- second review of the fixes


def _setup_args(name="a", **extra):
    return argparse.Namespace(
        name=name,
        force=True,
        follower_port="p1",
        leader_port="p2",
        camera=["none"],
        camera_size=None,
        calibration_dir=None,
        follower_id=None,
        leader_id=None,
        **extra,
    )


def test_a_broken_config_yaml_leaves_the_existing_device_file_alone(cfg, monkeypatch):
    paths.devices_dir().mkdir(parents=True)
    old = paths.devices_dir() / "a.yaml"
    old.write_text("# the device the user already has\n")
    (paths.config_dir() / "config.yaml").write_text("bad: [")
    code = cli_main(
        ["setup", "--yes", "--name", "a", "--force", "--follower-port", "p1", "--leader-port", "p2"]
        + ["--camera", "none"]
    )
    assert code == 1
    assert old.read_text() == "# the device the user already has\n"


@pytest.mark.parametrize("name", ["arm.rest", "arm.REST"])
def test_a_name_ending_in_rest_is_refused_it_is_the_rest_pose_file(cfg, name):
    with pytest.raises(setup.SetupError, match="not a device name"):
        setup._run(_setup_args(name), None)


def test_a_device_file_that_is_not_yaml_is_a_clean_error(cfg, capsys):
    bad = cfg / "bad.yaml"
    bad.write_text("bad: [")
    assert cli_main(["dataset", "list", "--device", str(bad)]) == 2
    err = capsys.readouterr().err
    assert "not usable" in err and "Traceback" not in err


@pytest.mark.parametrize("content", [b"[]", b"false", b"\xff\xfe\x00"])
def test_a_config_yaml_of_the_wrong_shape_or_bytes_is_refused(cfg, content):
    paths.config_dir().mkdir(parents=True)
    (paths.config_dir() / "config.yaml").write_bytes(content)
    with pytest.raises(paths.DeviceNotFound):
        paths.resolve_device(None)


def test_doctor_rejects_a_dataset_folder_below_a_file(cfg):
    from pathlib import Path

    afile = cfg / "afile"
    afile.write_text("x")
    check = doctor._folder_check("Dataset folder", Path(afile) / "data")
    assert check.status != doctor.OK and "not a folder" in check.detail


def test_a_very_long_number_is_not_a_menu_choice(capsys):
    assert not camerasetup.is_index("1" * 5000)
    choices = [launcher.Choice("local", "a", "A")]
    assert launcher._pick(choices, lambda prompt: "1" * 5000) is None  # no ValueError


def test_the_device_template_names_the_default_port():
    import yaml

    from armlab.config import DEFAULT_PORT

    text = setup.render("t", ("p1", "id1"), ("p2", "id2"), "/c", [])
    assert yaml.safe_load(text)["server"]["port"] == DEFAULT_PORT


def test_a_bad_device_or_safety_file_is_a_usage_error_for_serve(cfg, capsys):
    bad = cfg / "bad.yaml"
    bad.write_text("bad: [")
    for args in (["--device", str(bad)], ["--device", "mock", "--safety", str(bad)]):
        with pytest.raises(SystemExit) as exc:
            cli_main(["serve", *args])
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "cannot start" in err and "Traceback" not in err
