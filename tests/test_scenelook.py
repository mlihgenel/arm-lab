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


def desk(look="studio", material="oak", light=None, color=None):
    data = scenefile.content(DESK)
    data["look"], data["table"]["material"] = look, material
    if light is not None:
        data["light"] = light
    if color is not None:
        data["table"]["color"] = color
    return scenefile.validate(data)


def loaded(file):
    mujoco = pytest.importorskip("mujoco")
    return mujoco.MjModel.from_xml_string(scenebuild.build_user_scene_xml(file))


def drawn(file, camera="top"):
    """What a camera sees."""
    mujoco = pytest.importorskip("mujoco")
    model = loaded(file)
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    try:
        renderer = mujoco.Renderer(model, 240, 320)
    except Exception as exc:  # no screen, as on a server
        pytest.skip(f"nothing can be drawn here: {exc}")
    with renderer:
        renderer.update_scene(data, camera=camera)
        return renderer.render().astype(int)


SIDE = {"from": [0.22, 1.0, 1.0], "width": 90}  # far away, on the left
LAMP = {"from": [0.22, 0.0, 0.6], "width": 30}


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
    np = pytest.importorskip("numpy")
    pictures = {}
    for look, material in [*((n, "oak") for n in LOOKS), *(("studio", n) for n in MATERIALS)]:
        pictures[look, material] = drawn(desk(look, material))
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


# ---------------------------------------------------------------- a light of its own


def test_a_light_of_its_own_takes_the_place_of_that_of_the_look():
    model = loaded(desk("dusk", light={"sources": [SIDE, {**LAMP, "shadow": False}]}))
    assert model.nlight == 2
    assert list(model.light_castshadow) == [1, 0]
    side, lamp = model.light_dir
    assert side == pytest.approx([0, -(2**-0.5), -(2**-0.5)], abs=1e-6)
    assert lamp == pytest.approx([0, 0, -1], abs=1e-6)
    assert model.light_cutoff[1] == 15  # half of its width
    assert model.light_pos[1] == pytest.approx(LAMP["from"])
    dusk = [float(part) for part in scenelook.LOOKS["dusk"].ambient.split()]
    assert list(model.vis.headlight.ambient) == pytest.approx(dusk)


def test_only_a_level_makes_the_look_darker():
    full, half = loaded(desk("workshop")), loaded(desk("workshop", light={"level": 0.5}))
    assert half.nlight == full.nlight == 2
    assert half.light_diffuse == pytest.approx(full.light_diffuse / 2, abs=1e-6)
    assert list(half.vis.headlight.ambient) == pytest.approx(
        [part / 2 for part in full.vis.headlight.ambient], abs=1e-6
    )
    assert half.light_dir == pytest.approx(full.light_dir)


def test_one_is_about_as_bright_as_the_studio():
    studio = drawn(desk()).mean()
    own = drawn(desk(light={"sources": [{"from": [0.9, 0.5, 1.5], "width": 120}]})).mean()
    assert own == pytest.approx(studio, rel=0.15)


def test_the_light_comes_from_where_it_is_said():
    """The mug throws its shadow away from the light."""
    np = pytest.importorskip("numpy")
    middle = {}
    for name, side in (("left", 1.0), ("right", -1.0)):
        lamp = {"from": [0.3, side, 0.8], "width": 90}
        light = {"around": 0.3, "sources": [lamp]}
        with_shadow = drawn(desk(light=light, material="white"))
        light = {"around": 0.3, "sources": [{**lamp, "shadow": False}]}
        darker = drawn(desk(light=light, material="white")) - with_shadow
        middle[name] = np.argwhere(darker.sum(axis=2) > 60).mean(axis=0)
    assert abs(middle["left"] - middle["right"]).max() > 10


def test_a_lamp_lights_a_circle_and_a_level_makes_it_brighter():
    np = pytest.importorskip("numpy")
    off = drawn(desk(light={"around": 0.5, "sources": []}))
    narrow = drawn(desk(light={"around": 0.5, "sources": [LAMP]}))
    wide = drawn(desk(light={"around": 0.5, "sources": [{**LAMP, "width": 80}]}))
    bright = drawn(desk(light={"around": 0.5, "sources": [{**LAMP, "level": 2}]}))
    lit = [(np.abs(one - off).sum(axis=2) > 30).mean() for one in (narrow, wide)]
    assert 0 < 2 * lit[0] < lit[1]
    assert off.mean() < narrow.mean() < bright.mean()


def test_the_light_of_a_lamp_is_round():
    """Light is worked out at the corners of a surface: with few of them it would be a star."""
    np = pytest.importorskip("numpy")
    lamp = {**LAMP, "from": [0.28, -0.3, 0.5], "to": [0.28, -0.3, 0], "width": 40}
    off = drawn(desk(material="white", light={"around": 0.4, "sources": []}))
    lit = drawn(desk(material="white", light={"around": 0.4, "sources": [lamp]}))
    more = (lit - off).sum(axis=2)
    y, x = np.nonzero(more > 0.4 * np.percentile(more, 99))
    far = np.hypot(x - np.median(x), y - np.median(y))
    ways = np.arctan2(y - np.median(y), x - np.median(x))
    edge = [far[(ways >= a) & (ways < a + 0.4)].max() for a in np.arange(-3.1, 2.8, 0.4)]
    assert np.std(edge) / np.mean(edge) < 0.12


def test_the_colour_of_a_light_and_of_the_background_is_seen():
    red = drawn(desk(light={"sources": [{**SIDE, "color": "#ff3020"}]}, material="white"))
    assert red[..., 0].mean() > 1.3 * red[..., 2].mean()
    sky = drawn(desk(light={"background": ["#00ff00", "#00ff00"]}), "behind")
    assert (sky[..., 1] - sky[..., 0] > 200).mean() > 0.03


def test_the_table_has_a_colour_of_its_own():
    file = desk(color="#2040c0")
    root = ET.fromstring(scenebuild.build_user_scene_xml(file))
    assert scenelook.surface(root) is None and root.find("asset/texture[@name='table']") is None
    model = loaded(file)
    assert list(model.geom("table").rgba) == pytest.approx(
        [32 / 255, 64 / 255, 192 / 255, 1], abs=1e-3
    )
    assert model.mat_shininess[int(model.geom("table").matid[0])] == pytest.approx(0.3)
    picture = drawn(file)
    assert picture[..., 2].mean() > picture[..., 0].mean() + 40


def test_the_scene_id_follows_the_light_and_the_colour():
    files = [
        desk(),
        desk(color="#203040"),
        desk(light={"level": 0.9}),
        desk(light={"sources": [SIDE]}),
    ]
    assert len({scenebuild.UserTable(file).scene_id() for file in files}) == len(files)


@pytest.mark.parametrize("look", LOOKS)
def test_what_is_told_of_a_look_is_what_its_model_has(look):
    shown = scenelook.shown(look, None)
    model = loaded(desk(look))
    assert len(shown.sources) == model.nlight
    for n, source in enumerate(shown.sources):
        assert model.light_diffuse[n] == pytest.approx(source.color)
        assert model.light_castshadow[n] == source.shadow
    assert list(model.vis.headlight.ambient) == pytest.approx(shown.ambient)


def test_a_light_that_is_off_does_not_shine_on_anything():
    off = {"from": [0.22, -0.4, 0.6], "level": 0}
    model = loaded(desk(light={"sources": [off, SIDE]}))
    assert model.light_specular[0].max() == 0 and model.light_specular[1].max() > 0.1


def test_a_lamp_that_is_switched_off_is_not_there():
    lamps = [SIDE, {**LAMP, "enabled": False}]
    model = loaded(desk(light={"sources": lamps}))
    assert model.nlight == 1 and model.light_pos[0] == pytest.approx(SIDE["from"])
    assert loaded(desk(light={"sources": [{**one, "enabled": False} for one in lamps]})).nlight == 0
