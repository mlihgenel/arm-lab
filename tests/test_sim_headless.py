"""Drawing the simulation on a Linux computer without a screen, such as one reached over SSH.

MuJoCo opens a window there to draw in, and without a screen that ends the whole process.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from armlab import sim


@pytest.fixture
def linux(monkeypatch):
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "MUJOCO_GL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(sim.sys, "platform", "linux")
    there = {"EGL": "libEGL.so.1", "OSMesa": None}
    monkeypatch.setattr(sim, "find_library", there.get)
    return there


def test_without_a_screen_it_draws_on_the_graphics_card(linux):
    assert sim.way_to_draw() == "egl"


def test_without_a_screen_and_without_egl_it_draws_in_memory(linux):
    linux.update(EGL=None, OSMesa="libOSMesa.so.8")
    assert sim.way_to_draw() == "osmesa"


def test_without_any_way_to_draw_the_process_does_not_end(linux):
    linux.update(EGL=None)
    assert sim.way_to_draw() == "disable"


def test_without_any_way_to_draw_it_says_what_to_install(monkeypatch):
    monkeypatch.setenv("MUJOCO_GL", "disable")
    with pytest.raises(RuntimeError, match="sudo apt install libegl1 libgl1"):
        sim.renderer(None, 64, 48)


def test_every_picture_is_drawn_through_the_one_that_says_so():
    folder = Path(sim.__file__).parent
    direct = [f.name for f in folder.rglob("*.py") if ".Renderer(" in f.read_text("utf-8")]
    assert direct == ["__init__.py"]


def test_it_draws_in_the_size_that_was_asked_for():
    mujoco = pytest.importorskip("mujoco")
    model = mujoco.MjModel.from_xml_string("<mujoco><worldbody><light/></worldbody></mujoco>")
    drawn = sim.renderer(model, 64, 48)
    try:
        assert (drawn.width, drawn.height) == (64, 48)
    finally:
        drawn.close()


@pytest.mark.parametrize("screen", ["DISPLAY", "WAYLAND_DISPLAY"])
def test_with_a_screen_mujoco_decides(linux, monkeypatch, screen):
    monkeypatch.setenv(screen, ":0")
    assert sim.way_to_draw() is None


def test_what_the_person_chose_stays(linux, monkeypatch):
    monkeypatch.setenv("MUJOCO_GL", "osmesa")
    assert sim.way_to_draw() is None


@pytest.mark.parametrize("system", ["darwin", "win32"])
def test_other_systems_draw_without_a_screen_already(linux, monkeypatch, system):
    monkeypatch.setattr(sim.sys, "platform", system)
    assert sim.way_to_draw() is None
