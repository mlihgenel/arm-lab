"""Light and table surfaces of user scenes (``armlab.sim.scenelook``)."""

import itertools
import subprocess
import sys
import typing
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from armlab.sim import scene, scenebuild, scenefile, scenelook

ROOT = Path(__file__).parents[1]
DESK = scenefile.parse((ROOT / "tests/fixtures/scenes/tidy-desk.yaml").read_text("utf-8"))
MATERIALS = typing.get_args(scenefile.Table.model_fields["material"].annotation)
LOOKS = [name for name in scenelook.LOOKS]


def desk(look="studio", material="oak"):
    data = scenefile.content(DESK)
    data["look"], data["table"]["material"] = look, material
    return scenefile.validate(data)


def test_there_is_a_light_for_every_look_and_a_surface_for_every_material():
    known = typing.get_args(scenefile.SceneFile.model_fields["look"].annotation)
    assert {*LOOKS, "classic"} == set(known)
    assert set(MATERIALS) == set(scenelook.MATERIALS)


@pytest.mark.parametrize(("look", "material"), itertools.product(LOOKS, MATERIALS))
def test_every_look_and_material_loads(look, material):
    mujoco = pytest.importorskip("mujoco")
    model = mujoco.MjModel.from_xml_string(scenebuild.build_user_scene_xml(desk(look, material)))
    assert list(model.light_castshadow).count(1) == 1
    ambient = [float(part) for part in scenelook.LOOKS[look].ambient.split()]
    assert list(model.vis.headlight.ambient) == pytest.approx(ambient)
    surface = int(model.geom("table").matid[0])
    assert surface >= 0 and max(model.mat_texid[surface]) >= 0


def test_the_arm_is_white_as_in_the_panel_and_smooth():
    root = ET.fromstring(scenebuild.build_user_scene_xml(desk()))
    colors = {one.get("rgba") for one in root.iterfind("asset/material") if one.get("rgba")}
    assert colors == {scenelook.PRINT["rgba"], scenelook.MOTOR["rgba"]}
    look = (ROOT / "web/src/stage/three/look.ts").read_text("utf-8")
    printed = "".join(
        f"{round(float(part) * 255):02x}" for part in scenelook.PRINT["rgba"].split()[:3]
    )
    assert f"print: 0x{printed}" in look
    quality = root.find("visual/quality")
    assert int(quality.get("offsamples")) == 8 and int(quality.get("shadowsize")) >= 4096


def test_the_built_in_scenes_keep_their_arm():
    plain = DESK.model_copy(update={"look": "classic"})
    for xml in (scene.build_scene_xml(0), scenebuild.build_user_scene_xml(plain)):
        assert 'rgba="1 0.82 0.12 1"' in xml


def test_every_look_and_material_gives_another_picture():
    mujoco = pytest.importorskip("mujoco")
    np = pytest.importorskip("numpy")
    pictures = {}
    for look, material in [*((n, "oak") for n in LOOKS), *(("studio", n) for n in MATERIALS)]:
        file = desk(look, material)
        model = mujoco.MjModel.from_xml_string(scenebuild.build_user_scene_xml(file))
        data = mujoco.MjData(model)
        mujoco.mj_forward(model, data)
        try:
            renderer = mujoco.Renderer(model, 240, 320)
        except Exception as exc:  # no screen, as on a server
            pytest.skip(f"nothing can be drawn here: {exc}")
        with renderer:
            renderer.update_scene(data, camera="top")
            pictures[look, material] = renderer.render().astype(int)
    for (one, a), (other, b) in itertools.combinations(pictures.items(), 2):
        assert np.abs(a - b).mean() > 5, (one, other)
    for name, picture in pictures.items():
        assert (picture.min(axis=2) >= 254).mean() < 0.05, f"{name} is too bright"
        assert picture.mean() > 60, f"{name} is too dark"


def test_the_scene_id_changes_with_look_and_material():
    ids = [
        scenebuild.UserTable(desk(look, material)).scene_id()
        for look, material in itertools.product(LOOKS, MATERIALS)
    ]
    assert len(set(ids)) == len(ids)


def test_the_scene_id_is_of_the_surface_and_not_of_its_folder(tmp_path, monkeypatch):
    before = scenebuild.UserTable(desk()).scene_id()
    for file in scenelook.TEXTURES.glob("*.png"):
        (tmp_path / file.name).write_bytes(file.read_bytes())
    monkeypatch.setattr(scenelook, "TEXTURES", tmp_path)
    assert scenebuild.UserTable(desk()).scene_id() == before
    (tmp_path / "felt.png").write_bytes(b"other")
    assert scenebuild.UserTable(desk()).scene_id() == before
    (tmp_path / "oak.png").write_bytes(b"other")
    assert scenebuild.UserTable(desk()).scene_id() != before


def test_the_built_in_scenes_have_none_of_this():
    for name in scene.SCENES:
        root = ET.fromstring(scene.build_scene_xml(0, scene=name))
        assert root.find("asset/texture[@name='table']") is None
        assert [light.get("castshadow") for light in root.iter("light")] == ["false"]


def test_a_surface_has_the_colour_that_the_panel_knows_and_no_seam():
    cv2, np = pytest.importorskip("cv2"), pytest.importorskip("numpy")
    for material, color in scenelook.MATERIALS.items():
        picture = cv2.imread(str(scenelook.TEXTURES / f"{material}.png"))[:, :, ::-1].astype(float)
        assert picture.shape == (1024, 1024, 3)
        wanted = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
        assert picture.mean(axis=(0, 1)) == pytest.approx(wanted, abs=3), material
        # A larger table repeats it: from the last column to the first is a step like any other.
        steps = np.abs(np.diff(picture, axis=1)).mean()
        assert np.abs(picture[:, 0] - picture[:, -1]).mean() < 2 * steps + 1, material


def test_the_surfaces_are_the_ones_that_the_tool_makes(tmp_path):
    cv2, np = pytest.importorskip("cv2"), pytest.importorskip("numpy")
    tool = [sys.executable, str(ROOT / "tools/build_scene_textures.py"), str(tmp_path)]
    subprocess.run(tool, check=True, cwd=ROOT)
    kept = sorted(scenelook.TEXTURES.glob("*.png"))
    assert {file.stem for file in kept} == set(MATERIALS)
    assert sum(file.stat().st_size for file in kept) < 2_000_000
    for file in kept:
        a, b = (
            cv2.imread(str(folder / file.name)).astype(int) for folder in (file.parent, tmp_path)
        )
        assert np.abs(a - b).max() <= 1, file.name  # rounding may differ between computers
