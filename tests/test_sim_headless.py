"""Drawing the simulation on a Linux computer without a screen, such as one reached over SSH.

MuJoCo opens a window there to draw in, and without a screen that ends the whole process.
"""

from __future__ import annotations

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


def test_without_any_way_to_draw_mujoco_says_so_instead_of_ending_the_process(linux):
    linux.update(EGL=None)
    assert sim.way_to_draw() == "disable"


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
