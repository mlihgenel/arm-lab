"""Where the user's scenes are kept: nothing is overwritten unseen and nothing is deleted."""

from __future__ import annotations

import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from armlab import paths
from armlab.sim import scene, scenefile
from armlab.sim.scenestore import SceneConflict, SceneNotFound, SceneStore

EXAMPLE = Path(__file__).parent / "fixtures/scenes/tidy-desk.yaml"
DESK = scenefile.parse(EXAMPLE.read_text(encoding="utf-8"))


def titled(title: str) -> scenefile.SceneFile:
    return DESK.model_copy(update={"title": title})


@pytest.fixture
def store(tmp_path):
    return SceneStore(tmp_path / "scenes")


def rows(store) -> dict:
    return {row.name: row for row in store.list()}


def test_scenes_are_kept_with_the_data(tmp_path, monkeypatch):
    monkeypatch.setenv("ARMLAB_DATA_DIR", str(tmp_path))
    assert paths.scenes_dir() == tmp_path / "scenes"
    SceneStore().save("desk", DESK, None)
    assert (tmp_path / "scenes/desk.yaml").is_file()


def test_without_a_folder_there_are_the_built_in_scenes(store):
    assert [row.name for row in store.list()] == list(scene.SCENES)
    assert all(row.builtin and row.title and row.problem is None for row in store.list())
    assert not store.folder.exists()


def test_a_saved_scene_is_listed_and_read_back(store):
    saved = store.save("desk", DESK, None)
    assert store.get("desk") == DESK and saved == scenefile.revision(DESK)
    row = rows(store)["desk"]
    assert (row.title, row.revision, row.builtin, row.problem) == ("Tidy desk", saved, False, None)


def test_a_broken_file_is_listed_with_its_reason(store):
    store.save("desk", DESK, None)
    files = {
        "colour.yaml": EXAMPLE.read_bytes().replace(b'"#ff5f12"', b"red"),
        "latin.yaml": b"title: \xff\xfe",
        "empty.yaml": b"",
        "My Desk.yaml": EXAMPLE.read_bytes(),
        "cube.yaml": EXAMPLE.read_bytes(),
        ".hidden.yaml": b"",
        "notes.txt": b"",
    }
    for name, content in files.items():
        (store.folder / name).write_bytes(content)
    (store.folder / "folder.yaml").mkdir()
    found = store.list()
    broken = {row.name: row.problem for row in found if row.problem}
    assert set(broken) == {"colour", "latin", "empty", "My Desk", "cube", "folder"}
    assert "objects.0.color" in broken["colour"]
    assert [row.name for row in found if row.builtin] == list(scene.SCENES)
    assert rows(store)["desk"].problem is None
    with pytest.raises(scenefile.SceneError, match="color"):
        store.get("colour")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a pipe")
def test_a_pipe_in_the_folder_does_not_hang_the_list(store):
    store.folder.mkdir()
    os.mkfifo(store.folder / "pipe.yaml")
    done = threading.Thread(target=store.list, daemon=True)
    done.start()
    done.join(3)
    assert not done.is_alive()


def test_a_file_from_the_windows_editor_is_read(store):
    store.folder.mkdir()
    content = EXAMPLE.read_text(encoding="utf-8").replace("\n", "\r\n")
    (store.folder / "desk.yaml").write_bytes(b"\xef\xbb\xbf" + content.encode())
    assert store.get("desk") == DESK


def test_saving_over_a_newer_version_is_a_conflict(store):
    first = store.save("desk", DESK, None)
    second = store.save("desk", titled("Second"), first)
    for expected in (first, None, "", "0" * 12):
        with pytest.raises(SceneConflict):
            store.save("desk", titled("Third"), expected)
    assert store.get("desk").title == "Second" and rows(store)["desk"].revision == second


def test_a_scene_that_is_gone_is_not_made_again_by_an_old_editor(store):
    first = store.save("desk", DESK, None)
    store.trash("desk")
    with pytest.raises(SceneConflict):
        store.save("desk", titled("Late"), first)
    assert "desk" not in rows(store)


def test_a_broken_file_is_not_overwritten(store):
    store.folder.mkdir()
    (store.folder / "desk.yaml").write_text("title: [")
    for expected in (None, "0" * 12):
        with pytest.raises(SceneConflict):
            store.save("desk", DESK, expected)
    assert (store.folder / "desk.yaml").read_text() == "title: ["


def test_saving_without_a_change_keeps_the_comments(store):
    store.folder.mkdir()
    (store.folder / "desk.yaml").write_bytes(EXAMPLE.read_bytes())
    store.save("desk", DESK, scenefile.revision(DESK))
    assert (store.folder / "desk.yaml").read_bytes() == EXAMPLE.read_bytes()


def test_only_one_of_several_new_scenes_with_a_name_is_kept(store):
    results = []
    begin = threading.Barrier(8)

    def save(n):
        begin.wait()
        try:
            results.append(store.save("desk", titled(f"Desk {n}"), None))
        except SceneConflict:
            results.append(None)

    threads = [threading.Thread(target=save, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    [kept] = [result for result in results if result]
    assert len(results) == 8 and rows(store)["desk"].revision == kept


def test_what_could_not_be_read_again_is_not_saved(store):
    many = [DESK.objects[1].model_copy(update={"id": f"mug-{n}"}) for n in range(2000)]
    for bad in (
        DESK.model_copy(update={"title": ""}),
        DESK.model_copy(update={"look": "classic"}),
        DESK.model_copy(update={"objects": [DESK.objects[0], *many]}),
    ):
        with pytest.raises(scenefile.SceneError):
            store.save("desk", bad, None)
    assert "desk" not in rows(store)


@pytest.mark.parametrize("name", ["cube", "pencil", "nul", "../desk", "Desk"])
def test_no_file_gets_a_reserved_name(store, name):
    store.save("desk", DESK, None)
    with pytest.raises(scenefile.SceneError):
        store.save(name, DESK, None)
    with pytest.raises(scenefile.SceneError):
        store.copy("desk", name)
    with pytest.raises(scenefile.SceneError):
        store.trash(name)
    assert [p.name for p in store.folder.iterdir() if p.suffix == ".yaml"] == ["desk.yaml"]


@pytest.mark.parametrize("name", scene.SCENES)
def test_a_built_in_scene_can_be_copied(store, name):
    store.copy(name, "mine")
    mine, spec = store.get("mine"), scene._SCENE_SPECS[name]
    target, into = mine.objects[0], mine.containers[0]
    assert (mine.task.put, mine.task.into) == (target.id, into.id)
    assert target.start.x == pytest.approx(spec.reach_x)
    assert target.start.y == pytest.approx(spec.reach_y)
    assert into.at == spec.container_pos[:2] and into.inner == spec.container_inner
    assert into.height == spec.wall_height and mine.look != "classic"
    assert store.get(name).look == "classic"
    with pytest.raises(SceneConflict):
        store.copy(name, "mine")


def test_a_copy_has_a_title_of_its_own_that_fits(store):
    store.save("desk", titled("x" * 80), None)
    store.copy("desk", "other")
    assert store.get("other").title != "x" * 80


def test_trash_keeps_the_file(store):
    for n in range(2):  # the same name twice, in the same second
        store.save("desk", titled(f"Desk {n}"), None)
        store.trash("desk")
    kept = sorted((store.folder / ".trash").iterdir())
    titles = {scenefile.parse(file.read_text(encoding="utf-8")).title for file in kept}
    assert titles == {"Desk 0", "Desk 1"} and "desk" not in rows(store)
    with pytest.raises(SceneNotFound):
        store.trash("desk")
    with pytest.raises(SceneNotFound):
        store.get("desk")


def test_a_broken_scene_can_be_moved_to_the_trash(store):
    store.folder.mkdir()
    (store.folder / "desk.yaml").write_text("title: [")
    store.trash("desk")
    assert "desk" not in rows(store) and len(list((store.folder / ".trash").iterdir())) == 1


def test_scenes_are_read_without_mujoco():
    import subprocess

    code = (
        "import sys; sys.modules['mujoco'] = None\n"
        "from armlab.sim import scenefile, scenestore\n"
        f"scenefile.parse(open({str(EXAMPLE)!r}, encoding='utf-8').read())\n"
        "assert 'cv2' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True, cwd=Path(__file__).parents[1])


@pytest.mark.skipif(sys.platform == "win32", reason="links need a permission there")
def test_a_link_that_a_person_made_is_read_and_what_it_points_to_is_never_written(store, tmp_path):
    outside = tmp_path / "mine.yaml"
    outside.write_bytes(EXAMPLE.read_bytes())
    store.folder.mkdir()
    (store.folder / "desk.yaml").symlink_to(outside)
    (store.folder / "gone.yaml").symlink_to(tmp_path / "nothing.yaml")
    assert store.get("desk") == DESK
    with pytest.raises(scenefile.SceneError, match="not a file"):
        store.get("gone")
    store.save("desk", titled("Other"), scenefile.revision(DESK))
    assert store.get("desk").title == "Other"
    store.trash("desk")
    assert outside.read_bytes() == EXAMPLE.read_bytes()


def test_copies_made_at_the_same_time_all_get_a_name(store):
    store.save("desk", DESK, None)
    together = threading.Barrier(6)

    def copy(_):
        together.wait(5)
        return store.copy_free("desk")

    with ThreadPoolExecutor(6) as pool:
        names = [name for name, _ in pool.map(copy, range(6))]
    assert sorted(names) == ["desk-copy", *(f"desk-copy-{n}" for n in range(2, 7))]
    assert all(store.get(name).title == "Tidy desk copy" for name in names)
