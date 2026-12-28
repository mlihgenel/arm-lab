"""Whether datasets can be merged, and why not: read only, every reason at once."""

import json
import os
import re
import shutil
from pathlib import Path

import pytest

from armlab.cli import main
from armlab.recording import write_sidecar

pq = pytest.importorskip("pyarrow.parquet")
pa = pytest.importorskip("pyarrow")
pytest.importorskip("av")

FIXTURE = Path(__file__).parent / "fixtures" / "lr044_tiny"
FRONT = "observation.images.front"
REAL = {"source": "real", "calibration": {"follower": "a" * 64}}


def make(root, name, *, seed=0.0, episodes=2, side=REAL, task="pick the cube", still=False):
    """A valid dataset of the fixture's episodes. Another ``seed`` gives other joint values."""
    path = root / name
    shutil.copytree(FIXTURE, path)
    for file in [
        *path.glob("data/*/*"),
        *path.glob("meta/episodes/*/*"),
        *path.glob("videos/*/*/*"),
    ]:
        file.unlink()
    for i in range(episodes):
        name_in, name_out = f"chunk-000/file-{i % 2:03d}", f"chunk-000/file-{i:03d}"
        rows = pq.ParquetFile(FIXTURE / f"data/{name_in}.parquet").read().to_pylist()
        for row in rows:
            row["episode_index"] = i
            row["action"] = [0.0 if still else v + seed + i for v in row["action"]]
        pq.write_table(pa.Table.from_pylist(rows), path / f"data/{name_out}.parquet")
        (row,) = pq.ParquetFile(FIXTURE / f"meta/episodes/{name_in}.parquet").read().to_pylist()
        row = {k: v for k, v in row.items() if not k.startswith("stats/")}
        row.update({"episode_index": i, "tasks": [task], "data/file_index": i})
        row[f"videos/{FRONT}/file_index"] = i
        pq.write_table(pa.Table.from_pylist([row]), path / f"meta/episodes/{name_out}.parquet")
        videos = f"videos/{FRONT}"
        shutil.copy(FIXTURE / videos / f"{name_in}.mp4", path / videos / f"{name_out}.mp4")
    edit(path, lambda info: info.update(total_episodes=episodes, total_frames=12 * episodes))
    if side is not None:
        write_sidecar(path, {"recording_status": "complete", "episodes_saved": episodes, **side})
    return path


def edit(path, change):
    file = path / "meta/info.json"
    info = json.loads(file.read_text(encoding="utf-8"))
    change(info)
    file.write_text(json.dumps(info), encoding="utf-8")


def compare(*paths):
    from armlab.datasetmerge import compare

    return compare(list(paths))


def messages(records, code):
    return [r["message"] for r in records if r["code"] == code]


def codes(records):
    return [r["code"] for r in records]


@pytest.fixture
def pair(tmp_path):
    return make(tmp_path, "a"), make(tmp_path, "b", seed=100)


# ---------------------------------------------------------------- mergeable


def test_equal_datasets_can_be_merged(pair):
    result = compare(*pair)
    assert result.ok and result.blockers == [] and result.warnings == []
    assert (result.episodes, result.frames) == (4, 48)
    first = result.to_dict()["datasets"][0]
    assert first == {
        "name": "a",
        "path": str(pair[0]),
        "episodes": 2,
        "frames": 24,
        "fps": 30,
        "robot_type": "so101_follower",
        "cameras": {"front": "96x64"},
        "source": "real",
    }


ENCODER = {  # what LeRobot 0.7 adds to a video's info; 0.4 (the fixture) has none of these
    "video.g": 2,
    "video.crf": 30,
    "video.preset": "veryfast",
    "video.fast_decode": 0,
    "video.extra_options": {"threads": "2"},
    "video.video_backend": "pyav",
}


def as_lerobot_07(info):
    video = info["features"][FRONT]["info"]
    video["is_depth_map"] = video.pop("video.is_depth_map")
    video.update(ENCODER)


def test_datasets_of_both_lerobot_lines_can_be_merged(pair):
    edit(pair[1], as_lerobot_07)
    result = compare(*pair)
    assert result.ok and result.warnings == []


@pytest.mark.parametrize("key", ENCODER)
def test_encoder_settings_do_not_block(pair, key):
    for path in pair:
        edit(path, as_lerobot_07)
    edit(pair[1], lambda i: i["features"][FRONT]["info"].update({key: "other"}))
    assert compare(*pair).ok


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("video.codec", "av1", "Camera front has different video codecs: h264 (a), av1 (b)."),
        (
            "video.pix_fmt",
            "yuv444p",
            "Camera front has different pixel formats: yuv420p (a), yuv444p (b).",
        ),
        ("video.fps", 15, "Camera front has different video frame rates: 30 (a), 15 (b)."),
        ("video.channels", 1, "Camera front differs in video.channels: 3 (a), 1 (b)."),
        ("has_audio", True, "Camera front differs in has_audio: false (a), true (b)."),
        ("has_audio", ..., "Camera front differs in has_audio: false (a), not recorded (b)."),
        ("other", None, "Camera front differs in other: not recorded (a), null (b)."),
    ],
)
def test_what_the_video_holds_must_be_equal(pair, key, value, message):
    def change(info):
        video = info["features"][FRONT]["info"]
        video[key] = value
        if value is ...:
            del video[key]

    edit(pair[1], change)
    assert [b["message"] for b in compare(*pair).blockers] == [message]


def test_a_video_without_information_is_one_difference(pair):
    edit(pair[1], lambda i: i["features"][FRONT].pop("info"))
    assert [b["message"] for b in compare(*pair).blockers] == [
        "Camera front has different video codecs: h264 (a), not recorded (b)."
    ]


def test_size_rate_and_storage_are_not_repeated_by_the_video_information(tmp_path):
    a, b, c = (make(tmp_path, n, seed=s) for n, s in (("a", 0), ("b", 100), ("c", 200)))

    def larger(info):
        info["fps"] = 15
        info["features"][FRONT]["shape"] = [480, 640, 3]
        info["features"][FRONT]["info"].update(
            {"video.height": 480, "video.width": 640, "video.fps": 15}
        )

    def images(info):
        info["features"][FRONT]["dtype"] = "image"
        del info["features"][FRONT]["info"]

    edit(b, larger)
    edit(c, images)
    assert codes(compare(a, b).blockers) == ["fps", "camera_size"]
    assert codes(compare(a, c).blockers) == ["camera_storage"]
    # The codec still differs between the two that are videos.
    edit(b, lambda i: i["features"][FRONT]["info"].update({"video.codec": "av1"}))
    assert messages(compare(a, b, c).blockers, "camera_codec") == [
        "Camera front has different video codecs: h264 (a), av1 (b)."
    ]


def _changes():
    """Every kind of difference between two feature tables: id -> change of the second one."""
    front, info = lambda f: f[FRONT], lambda f: f[FRONT]["info"]
    changes = {
        "nothing": lambda f: None,
        "lerobot 0.7": lambda f: as_lerobot_07({"features": f}),
        "no info": lambda f: front(f).pop("info"),
        "empty info": lambda f: front(f).update(info={}),
        "null info": lambda f: front(f).update(info=None),
        "video_info": lambda f: front(f).update(video_info={"video.codec": "h264"}),
        "video_info crf": lambda f: front(f).update(video_info={"video.crf": 30}),
        "depth in video_info": lambda f: front(f).update(video_info={"video.is_depth_map": True}),
        "no depth in video_info": lambda f: front(f).update(
            video_info={"video.is_depth_map": False}
        ),
        "other depth in video_info": lambda f: front(f).update(video_info={"is_depth_map": False}),
        "depth": lambda f: info(f).update({"video.is_depth_map": True}),
        "depth, new name": lambda f: info(f).update(is_depth_map=True),
        "no depth marker": lambda f: info(f).pop("video.is_depth_map"),
        "size": lambda f: front(f).update(shape=[480, 640, 3]),
        "size in info": lambda f: info(f).update({"video.height": 480}),
        "image": lambda f: front(f).update(dtype="image"),
        "layout": lambda f: front(f).update(names=["width", "height", "channels"]),
        "camera name": lambda f: f.update({"observation.images.wrist": f.pop(FRONT)}),
        "camera key": lambda f: f.update(front=f.pop(FRONT)),
        "no camera": lambda f: f.pop(FRONT),
        "feature more": lambda f: f.update(extra={"dtype": "bool", "shape": [1], "names": None}),
        "feature less": lambda f: f.pop("timestamp"),
        "no names": lambda f: f["timestamp"].pop("names"),
        "joint order": lambda f: f["action"]["names"].reverse(),
        "joint more": lambda f: f["action"].update(names=[*f["action"]["names"], "x"], shape=[7]),
        "joints as object": lambda f: f["action"].update(names={"motors": f["action"]["names"]}),
        "joint type": lambda f: f["observation.state"].update(dtype="float64"),
        "field more": lambda f: f["action"].update(unit="degrees"),
        "null field more": lambda f: f["action"].update(unit=None),
        "fps in a feature": lambda f: f["action"].update(fps=30.0),
        "info of joints": lambda f: f["action"].update(info={"x": 1}),
        "crf of joints": lambda f: f["action"].update(info={"video.crf": 1}),
        "depth joints": lambda f: f["action"].update(info={"is_depth_map": True}),
    }
    video = json.loads((FIXTURE / "meta/info.json").read_text())["features"][FRONT]["info"]
    for key in sorted({*video, *ENCODER} - {"video.is_depth_map"}):
        changes[f"other {key}"] = lambda f, k=key: info(f).update({k: "other"})
        changes[f"null {key}"] = lambda f, k=key: info(f).update({k: None})
        changes[f"no {key}"] = lambda f, k=key: info(f).pop(k, None)
    return changes


@pytest.mark.parametrize("name", _changes())
def test_the_answer_is_the_one_lerobot_gives(pair, name):
    utils = pytest.importorskip("lerobot.datasets.feature_utils")
    if not hasattr(utils, "features_equal_for_merge"):
        pytest.skip("needs LeRobot 0.7")
    edit(pair[1], lambda info: _changes()[name](info["features"]))
    one, two = (json.loads((p / "meta/info.json").read_text())["features"] for p in pair)
    # Only the features: some changes also make the dataset fail its own check.
    differences = [b for b in compare(*pair).blockers if b["code"] != "failed_check"]
    assert (not differences) == utils.features_equal_for_merge(one, two), differences


def test_a_depth_camera_is_not_a_colour_camera(pair):
    edit(pair[1], lambda i: i["features"][FRONT]["info"].update({"video.is_depth_map": True}))
    assert messages(compare(*pair).blockers, "camera") == [
        "Camera front differs in is_depth_map: false (a), true (b)."
    ]


# ---------------------------------------------------------------- blockers


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("fps", 15, "The frame rates differ: 30 (a), 15 (b)."),
        ("robot_type", "koch", "The robot types differ: so101_follower (a), koch (b)."),
        ("robot_type", None, "The robot types differ: so101_follower (a), not recorded (b)."),
        ("codebase_version", "v3.1", "The dataset format versions differ: v3.0 (a), v3.1 (b)."),
    ],
)
def test_general_values_must_be_equal(pair, key, value, message):
    edit(pair[1], lambda info: info.update({key: value}))
    result = compare(*pair)
    assert not result.ok
    # Another frame rate also makes the fixture's videos too long or short: not looked at here.
    assert {"code": key, "message": message, "datasets": ["a", "b"]} in result.blockers


@pytest.mark.parametrize("key", ["action", "observation.state"])
def test_joint_order_and_type_must_be_equal(pair, key):
    def change(info):
        info["features"][key]["names"].reverse()
        info["features"][key]["dtype"] = "float64"

    edit(pair[1], change)
    blockers = compare(*pair).blockers
    assert codes(blockers) == ["joints", "feature"]
    assert blockers[0]["message"].startswith(f"The joints of {key} differ: [shoulder_pan.pos, ")
    assert "(a), [gripper.pos, wrist_roll.pos, " in blockers[0]["message"]
    assert blockers[1]["message"] == (
        f"The feature {key} differs in dtype: float32 (a), float64 (b)."
    )


def test_a_joint_more_is_one_difference(pair):
    def change(info):
        info["features"]["action"]["names"].append("extra.pos")
        info["features"]["action"]["shape"] = [7]

    edit(pair[1], change)
    assert codes(compare(*pair).blockers) == ["joints"]


def test_camera_name_size_and_storage(tmp_path):
    a, b, c = (make(tmp_path, n, seed=s) for n, s in (("a", 0), ("b", 100), ("c", 200)))
    edit(b, lambda i: i["features"][FRONT].update(shape=[480, 640, 3], dtype="image"))
    edit(c, lambda i: i["features"].update({"observation.images.wrist": i["features"].pop(FRONT)}))
    blockers = compare(a, b, c).blockers
    assert messages(blockers, "camera_names") == [
        "The cameras differ: [front] (a, b), [wrist] (c)."
    ]
    assert messages(blockers, "camera_size") == [
        "The sizes of camera front differ: 96x64 (a), 640x480 (b)."
    ]
    assert messages(blockers, "camera_storage") == [
        "Camera front is stored differently: video (a), image (b)."
    ]


def test_any_other_feature_must_be_equal(pair):
    def change(info):
        info["features"]["timestamp"]["dtype"] = "float64"
        info["features"]["next.reward"] = {"dtype": "float32", "shape": [1], "names": None}

    edit(pair[1], change)
    assert messages(compare(*pair).blockers, "feature") == [
        "The feature timestamp differs in dtype: float32 (a), float64 (b).",
        "The feature next.reward is missing in a (present in b).",
    ]


def test_an_unfinished_dataset(tmp_path):
    a = make(tmp_path, "a")
    b = make(tmp_path, "b", seed=100, side={**REAL, "recording_status": "in_progress"})
    assert compare(a, b).blockers == [
        {
            "code": "not_complete",
            "message": "b was not completed (recording status: in_progress).",
            "datasets": ["b"],
        }
    ]


def test_a_dataset_that_fails_its_check(pair):
    (pair[1] / f"videos/{FRONT}/chunk-000/file-001.mp4").unlink()
    assert compare(*pair).blockers == [
        {
            "code": "failed_check",
            "message": "b failed its check: episode 1: data or video is missing",
            "datasets": ["b"],
        }
    ]


def test_an_empty_dataset(tmp_path):
    a, b = make(tmp_path, "a"), make(tmp_path, "b", episodes=0)
    result = compare(a, b)
    assert messages(result.blockers, "empty") == ["b has no episodes."]
    assert "size" not in codes(result.warnings)


def test_the_follower_calibrations_differ(tmp_path):
    a = make(tmp_path, "a")
    b = make(tmp_path, "b", seed=100, side={**REAL, "calibration": {"follower": "b" * 64}})
    assert messages(compare(a, b).blockers, "calibration") == [
        "The follower calibrations differ: aaaaaaaaaaaa (a), bbbbbbbbbbbb (b)."
    ]


def test_a_renamed_copy_with_other_episode_numbers(tmp_path):
    a = make(tmp_path, "a")
    b = make(tmp_path, "b", seed=100)
    # The second episode of a, as the first of b.
    file = pq.ParquetFile(a / "data/chunk-000/file-001.parquet").read().to_pylist()
    for row in file:
        row["episode_index"] = 0
    pq.write_table(pa.Table.from_pylist(file), b / "data/chunk-000/file-000.parquet")
    assert compare(a, b).blockers == [
        {
            "code": "same_episodes",
            "message": "The same episode is in more than one dataset: 2 (a), 1 (b).",
            "datasets": ["a", "b"],
        }
    ]


def test_a_whole_copy_is_one_blocker(tmp_path):
    a = make(tmp_path, "a", episodes=4)
    b = shutil.copytree(a, tmp_path / "b")
    assert messages(compare(a, b).blockers, "same_episodes") == [
        "The same 4 episodes are in more than one dataset: 1-4 (a), 1-4 (b)."
    ]


def test_all_blockers_are_shown_together(tmp_path):
    a = make(tmp_path, "a")
    b = make(
        tmp_path,
        "b",
        side={"recording_status": "incomplete", "calibration": {"follower": "b" * 64}},
    )

    def change(info):
        info.update(robot_type="koch", codebase_version="v3.1")
        info["features"][FRONT]["shape"] = [480, 640, 3]
        info["features"]["action"]["names"].reverse()

    edit(b, change)
    assert codes(compare(a, b).blockers) == [
        "not_complete",
        "robot_type",
        "codebase_version",
        "joints",
        "camera_size",
        "calibration",
        "same_episodes",
    ]


# ---------------------------------------------------------------- warnings


def test_one_dataset_is_much_larger(tmp_path):
    a = make(tmp_path, "a", episodes=10)
    result = compare(a, make(tmp_path, "b", seed=100))
    assert result.ok and messages(result.warnings, "size") == [
        "One dataset has at least 5 times the episodes of another: 10 (a), 2 (b)."
    ]
    smaller = make(tmp_path, "c", seed=200, episodes=9)
    assert "size" not in codes(compare(smaller, tmp_path / "b").warnings)


def test_task_texts_differ(tmp_path):
    a = make(tmp_path, "a", task="sort the pens")
    b = make(tmp_path, "b", seed=100, task="put the pen\nin the box")
    result = compare(a, b)
    assert result.ok and messages(result.warnings, "tasks") == [
        'The task texts differ: "sort the pens" (a), "put the pen\\nin the box" (b).'
    ]


def test_motion_warnings_name_their_dataset(tmp_path):
    a, b = make(tmp_path, "a"), make(tmp_path, "b", episodes=1, still=True)
    result = compare(a, b)
    assert result.ok and messages(result.warnings, "motion") == [
        "b: Episode 1: the arm never moved",
        "b: The gripper never moved in any episode",
    ]


def test_timing_problems(tmp_path):
    marked = [{"index": 0, "timing_ok": True}, {"index": 1, "timing_ok": False}, "broken"]
    b = make(tmp_path, "b", seed=100, side={**REAL, "episodes": marked})
    result = compare(make(tmp_path, "a"), b)
    assert result.ok and messages(result.warnings, "timing") == [
        "b has timing problems in episode 2."
    ]


def test_an_unknown_calibration(tmp_path):
    a, b = make(tmp_path, "a"), make(tmp_path, "b", seed=100, side={"source": "real"})
    result = compare(a, b)
    assert result.ok and result.warnings == [
        {
            "code": "calibration_unknown",
            "message": "The follower calibration is not recorded: b.",
            "datasets": ["b"],
        }
    ]


def test_an_episode_repeated_inside_one_dataset(tmp_path):
    a, b = make(tmp_path, "a", still=True), make(tmp_path, "b")
    for name in ("data", "meta/episodes"):  # the same frames under another number
        first, second = (b / name / f"chunk-000/file-00{i}.parquet" for i in (0, 1))
        rows = pq.ParquetFile(first).read().to_pylist()
        for row in rows:
            row["episode_index"] = 1
            if name != "data":
                row["data/file_index"] = row[f"videos/{FRONT}/file_index"] = 1
        pq.write_table(pa.Table.from_pylist(rows), second)
    result = compare(a, b)
    assert result.ok and messages(result.warnings, "repeated_episodes") == [
        "b: Episode 2 is a copy of episode 1"
    ]
    assert not [m for m in messages(result.warnings, "motion") if "copy" in m]


def test_joint_values_that_cannot_be_read(pair):
    for file in pair[1].glob("data/*/*.parquet"):
        table = pq.ParquetFile(file).read()
        pq.write_table(table.drop_columns(["observation.state"]), file)
    result = compare(*pair)
    assert result.ok and messages(result.warnings, "episodes_unread") == [
        "b: its joint values could not be read, so repeated episodes are not found."
    ]


# ---------------------------------------------------------------- source


@pytest.mark.parametrize("value", [None, "simulated", 3, ["real"]])
def test_an_unknown_source_is_never_called_real(tmp_path, value):
    side = {**REAL, "source": value}
    if value is None:
        del side["source"]
    result = compare(make(tmp_path, "a"), make(tmp_path, "b", seed=100, side=side))
    assert result.ok and [d["source"] for d in result.to_dict()["datasets"]] == ["real", None]
    assert result.warnings == [
        {
            "code": "source_unknown",
            "message": "The source (real or simulated) is not recorded: b.",
            "datasets": ["b"],
        }
    ]


@pytest.mark.parametrize("source", ["sim", "mock"])
def test_a_simulated_arm_has_no_calibration_to_compare(tmp_path, source):
    side = {"source": source, "calibration": {"follower": "b" * 64}}
    result = compare(make(tmp_path, "a"), make(tmp_path, "b", seed=100, side=side))
    assert result.ok and messages(result.warnings, "source") == [
        f"The datasets come from different sources: real (a), {source} (b)."
    ]


def in_look(look, material, **more):
    file = {"look": look, "table": {"material": material}}
    return {"source": "sim", "sim": {"scene": "desk", "scene_id": "x", "file": file, **more}}


CUBE = {"source": "sim", "sim": {"scene": "cube", "scene_id": "y"}}


def test_merging_two_looks_warns(tmp_path):
    a = make(tmp_path, "a", side=in_look("studio", "oak"))
    b = make(tmp_path, "b", seed=100, side=in_look("dusk", "oak"))
    c = make(tmp_path, "c", seed=200, side=CUBE)
    result = compare(a, b, c)
    assert result.ok and messages(result.warnings, "look") == [
        "The simulated scenes look different: studio light on oak (a), dusk light on oak (b), "
        "built-in (c). A model sees the difference."
    ]


def test_a_light_and_a_table_colour_of_their_own_are_other_looks(tmp_path):
    def side(light=None, color=None):
        made = in_look("studio", "oak")
        made["sim"]["file"] |= {"light": light} if light else {}
        made["sim"]["file"]["table"] |= {"color": color} if color else {}
        return made

    a = make(tmp_path, "a", side=side())
    b = make(tmp_path, "b", seed=100, side=side({"level": 0.5}))
    c = make(tmp_path, "c", seed=200, side=side({"level": 0.6}))
    d = make(tmp_path, "d", seed=300, side=side(color="#203040"))
    (said,) = messages(compare(a, b, c, d).warnings, "look")
    assert "studio light on oak (a)" in said and "studio light on #203040 (d)" in said
    lights = re.findall(r"own light (\w{4}) on oak", said)
    assert len(set(lights)) == 2
    same = make(tmp_path, "e", seed=400, side=side({"level": 0.5}))
    assert "look" not in codes(compare(b, same).warnings)


def test_one_look_is_nothing_to_warn_about(tmp_path):
    a = make(tmp_path, "a", side=in_look("studio", "oak"))
    b = make(tmp_path, "b", seed=100, side=in_look("studio", "oak", scene="other"))
    real = make(tmp_path, "real", seed=200)
    assert "look" not in codes(compare(a, b, real).warnings)


def test_one_scene_that_was_drawn_differently_warns(tmp_path):
    """Its file is the same, but the arm in the pictures was yellow and is white now."""
    a = make(tmp_path, "a", side=in_look("studio", "oak", scene_id="old"))
    b = make(tmp_path, "b", seed=100, side=in_look("studio", "oak", scene_id="new"))
    parts = [in_look("studio", "oak", scene_id="new"), in_look("dusk", "oak")]
    c = make(tmp_path, "c", seed=200, side={"source": "sim", "merged": {"sources": parts}})
    said = [
        "The same scene was simulated by different versions of arm-lab. Things in it may look or "
        "move differently: a, b. A model sees the difference."
    ]
    assert messages(compare(a, b).warnings, "look") == said
    assert said[0].replace("a, b.", "a, c.") in messages(compare(a, c).warnings, "look")
    assert "look" not in codes(compare(b, make(tmp_path, "d", seed=300, side=b_side())).warnings)


def test_a_built_in_scene_with_other_physics_warns(tmp_path):
    """Its cube weighed 20 g and sank into the table; now it is 30 g and does not."""

    def cube(scene_id, scene="cube"):
        return {"source": "sim", "sim": {"scene": scene, "scene_id": scene_id, "gripper_turn": 0}}

    a = make(tmp_path, "a", side=cube("c2e48b494c6ae0b7"))
    b = make(tmp_path, "b", seed=100, side=cube("1e521e1fdc4e0b73"))
    c = make(tmp_path, "c", seed=200, side=cube("1e521e1fdc4e0b73"))
    pencil = make(tmp_path, "d", seed=300, side=cube("96a7b8bb54ceec61", "pencil"))
    assert "move differently: a, b." in messages(compare(a, b).warnings, "look")[0]
    assert "look" not in codes(compare(b, c, pencil).warnings)


def test_another_title_or_task_text_is_still_the_same_scene(tmp_path):
    a = in_look("studio", "oak", scene_id="old")
    b = in_look("studio", "oak", scene_id="new")
    task = {"put": "block", "into": "tray"}
    a["sim"]["file"] |= {"title": "Desk", "task": {"text": "Put it in", **task}}
    b["sim"]["file"] |= {"title": "My desk", "task": {"text": "Tidy up", **task}}
    paths = make(tmp_path, "a", side=a), make(tmp_path, "b", seed=100, side=b)
    assert "look" in codes(compare(*paths).warnings)
    b["sim"]["file"]["task"]["put"] = "mug"  # another scene
    paths = make(tmp_path, "c", side=a), make(tmp_path, "d", seed=100, side=b)
    assert "look" not in codes(compare(*paths).warnings)


def b_side():
    return in_look("studio", "oak", scene_id="new")


def test_a_merged_dataset_has_the_looks_of_its_parts(tmp_path):
    parts = [in_look("studio", "oak"), in_look("dusk", "felt"), in_look("studio", "oak")]
    merged = {"source": "sim", "merged": {"sources": parts}}
    a = make(tmp_path, "a", side=merged)
    b = make(tmp_path, "b", seed=100, side=in_look("studio", "oak"))
    (said,) = messages(compare(a, b).warnings, "look")
    assert "dusk light on felt and studio light on oak (a), studio light on oak (b)" in said


@pytest.mark.parametrize(
    "sim",
    [
        *(None, 3, [], {"file": 3}, {"file": {"look": ["x"], "table": 4}}, {"scene_id": ""}),
        {"file": {"look": "", "table": {"material": "oak"}}},
        {"file": {"look": "dusk", "table": {"material": ""}}},
    ],
)
def test_a_damaged_scene_record_has_no_look(tmp_path, sim):
    a = make(tmp_path, "a", side={"source": "sim", "sim": sim})
    b = make(tmp_path, "b", seed=100, side=in_look("studio", "oak"))
    assert "look" not in codes(compare(a, b).warnings)


def test_old_datasets_without_a_source_compare_their_calibration(tmp_path):
    paths = [
        make(tmp_path, n, seed=s, side={"calibration": {"follower": n * 64}})
        for n, s in (("a", 0), ("b", 100))
    ]
    assert codes(compare(*paths).blockers) == ["calibration"]


def test_no_source_anywhere_is_only_shown_in_the_table(tmp_path):
    side = {"calibration": REAL["calibration"]}
    a, b = make(tmp_path, "a", side=side), make(tmp_path, "b", seed=100, side=side)
    result = compare(a, b)
    assert result.warnings == [] and [d.source for d in result.datasets] == [None, None]


# ---------------------------------------------------------------- several datasets


def test_three_datasets_in_any_order(tmp_path):
    a, b, c = (make(tmp_path, n, seed=s) for n, s in (("a", 0), ("b", 100), ("c", 200)))
    edit(b, lambda info: info.update(robot_type="koch"))
    result = compare(a, b, c)
    assert messages(result.blockers, "robot_type") == [
        "The robot types differ: so101_follower (a, c), koch (b)."
    ]
    assert result.to_dict() == compare(a, b, c).to_dict()
    other = compare(c, b, a)
    assert messages(other.blockers, "robot_type") == [
        "The robot types differ: so101_follower (c, a), koch (b)."
    ]

    def found(r):
        return {(x["code"], frozenset(x["datasets"])) for x in r.blockers + r.warnings}

    assert found(result) == found(other)


def test_datasets_with_one_folder_name_are_told_apart(tmp_path):
    a, b = make(tmp_path / "x", "demo"), make(tmp_path / "y", "demo", seed=100)
    edit(b, lambda info: info.update(robot_type="koch"))
    (blocker,) = compare(a, b).blockers
    assert blocker["datasets"] == [str(a), str(b)]


def test_the_current_folder_has_a_name(pair, monkeypatch):
    monkeypatch.chdir(pair[0])
    first = compare(Path("."), Path("../b")).to_dict()["datasets"][0]
    assert (first["name"], Path(first["path"])) == ("a", Path.cwd())


def test_nothing_is_written(tmp_path):
    a = make(tmp_path, "a")
    b = make(tmp_path, "b", side={"recording_status": "in_progress"})

    def snapshot():
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for root in (a, b)
            for p in [root, *root.rglob("*")]
        }

    before = snapshot()
    compare(a, b)
    main(["dataset", "compare", str(a), str(b), "--device", "mock"])
    assert snapshot() == before


# ---------------------------------------------------------------- damaged files


@pytest.mark.parametrize(
    ("change", "shown"),
    [
        (lambda i: i.update(fps="fast"), '"fps": "fast"'),
        (lambda i: i.update(fps=True), '"fps": true'),
        (lambda i: i.update(robot_type=["x"]), '"robot_type": ["x"]'),
        (lambda i: i.update(codebase_version=3), '"codebase_version": 3'),
        (lambda i: i.update(features=[]), '"features": []'),
        (lambda i: i["features"].update(action="x"), '"features.action": "x"'),
        (lambda i: i["features"]["action"].update(shape="6"), '"features.action.shape": "6"'),
        (lambda i: i["features"]["action"].update(names=6), '"features.action.names": 6'),
        (lambda i: i["features"][FRONT].update(dtype=[1]), f'"features.{FRONT}.dtype": [1]'),
    ],
)
def test_fields_of_a_wrong_type_are_blockers_even_when_equal(pair, change, shown):
    for path in pair:
        edit(path, change)
    blockers = compare(*pair).blockers
    assert messages(blockers, "unusable_info") == [
        f"{name}: meta/info.json has an unusable value, {shown}." for name in ("a", "b")
    ]


@pytest.mark.parametrize("key", ["total_episodes", "total_frames", "data_path", "video_path"])
@pytest.mark.parametrize("value", [None, "x", [], {}, -1])
def test_other_damaged_fields_do_not_raise(pair, key, value):
    edit(pair[1], lambda info: info.update({key: value}))
    result = compare(*pair)
    assert not result.ok and all(b["datasets"] == ["b"] for b in result.blockers)


def test_a_damaged_record(pair):
    write_sidecar(
        pair[1],
        {"recording_status": ["complete"], "calibration": 3, "episodes": 4, "source": {}},
    )
    result = compare(*pair)
    assert codes(result.blockers) == ["not_complete"]
    (pair[1] / "meta/armlab.json").write_text("{")
    assert messages(compare(*pair).blockers, "unreadable_record") == [
        "b: meta/armlab.json cannot be read."
    ]


def test_a_dataset_without_a_record_was_not_recorded_here(tmp_path):
    result = compare(make(tmp_path, "a"), make(tmp_path, "b", seed=100, side=None))
    assert result.ok and codes(result.warnings) == ["calibration_unknown", "source_unknown"]


def test_every_unreadable_dataset_is_named(pair):
    from armlab.datasetmerge import CompareError

    (pair[0] / "meta/info.json").write_text("{")
    (pair[1] / "meta/info.json").write_text("[]")
    with pytest.raises(CompareError) as error:
        compare(*pair)
    assert str(pair[0]) in str(error.value) and str(pair[1]) in str(error.value)


# ---------------------------------------------------------------- command line


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    for name in ("CONFIG", "DATA", "STATE"):
        monkeypatch.setenv(f"ARMLAB_{name}_DIR", str(tmp_path / name.lower()))
    monkeypatch.setattr("armlab.cli.dataset._recording_path", lambda args: None)

    def run(*args):
        code = main(["dataset", "compare", *map(str, args), "--device", "mock"])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return run


def test_cli_prints_a_table_and_the_answer(cli, tmp_path):
    root = tmp_path / "data/datasets"
    make(root, "first", episodes=10)
    make(root, "b", seed=100, side={"calibration": REAL["calibration"]})
    code, out, err = cli("first", root / "b")  # a name and a path
    assert (code, err) == (0, "")
    assert out.splitlines() == [
        "first  10 episodes  120 frames  30 fps  front 96x64  real",
        "b       2 episodes   24 frames  30 fps  front 96x64  not recorded",
        "",
        "These datasets can be merged: 12 episodes, 144 frames.",
        "  Warning: One dataset has at least 5 times the episodes of another: 10 (first), 2 (b).",
        "  Warning: The source (real or simulated) is not recorded: b.",
    ]


def test_cli_blockers_and_json(cli, pair):
    edit(pair[1], lambda info: info.update(robot_type="koch", codebase_version="v3.1"))
    code, out, _ = cli(*pair)
    assert code == 1
    assert out.splitlines()[3:] == [
        "These datasets cannot be merged:",
        "  The robot types differ: so101_follower (a), koch (b).",
        "  The dataset format versions differ: v3.0 (a), v3.1 (b).",
    ]
    code, out, _ = cli(*pair, "--json")
    result = json.loads(out)
    assert code == 1 and result["ok"] is False
    assert set(result) == {"ok", "episodes", "frames", "datasets", "blockers", "warnings"}
    assert codes(result["blockers"]) == ["robot_type", "codebase_version"]


def test_cli_needs_two_different_datasets(cli, pair, tmp_path):
    with pytest.raises(SystemExit) as exit_:
        cli(pair[0])
    assert exit_.value.code == 2
    code, out, err = cli(pair[0], pair[1], pair[0])
    assert (code, out) == (2, "") and "the same dataset" in err
    link = tmp_path / "link"
    try:
        os.symlink(pair[0], link, target_is_directory=True)
    except OSError:
        pytest.skip("no symbolic links here")
    code, out, err = cli(pair[0], link)
    assert (code, out) == (2, "") and "the same dataset" in err


def test_cli_names_every_missing_dataset(cli, pair):
    code, out, err = cli("nope", pair[0], "neither", "--json")
    assert (code, out) == (2, "")
    assert err.count("error: no dataset at") == 2


def test_cli_unreadable_info(cli, pair):
    (pair[1] / "meta/info.json").write_text("{")
    code, out, err = cli(*pair, "--json")
    assert (code, out) == (2, "")
    assert err == f"error: meta/info.json is missing or unreadable in {pair[1]}\n"


def test_cli_refuses_the_dataset_being_recorded(cli, pair, monkeypatch):
    monkeypatch.setattr("armlab.cli.dataset._recording_path", lambda args: pair[1].resolve())
    code, out, err = cli(*pair)
    assert (code, out) == (2, "")
    assert err == "error: the agent is recording this dataset; stop it first\n"


def test_cli_asks_again_once_it_holds_the_locks(cli, pair, monkeypatch):
    """A recording that was just being opened when the names were looked up."""
    answers = iter([None, None])
    monkeypatch.setattr(
        "armlab.cli.dataset._recording_path", lambda args: next(answers, pair[1].resolve())
    )
    code, out, err = cli(*pair)
    assert (code, out) == (2, "") and "recording this dataset" in err


def test_cli_holds_the_locks_and_reports_a_busy_dataset(cli, pair, monkeypatch):
    from armlab import datasetmerge
    from armlab.jobs import busy_dataset, lock_dataset

    with lock_dataset(pair[1]):
        code, out, err = cli(*pair)
    assert (code, out) == (2, "") and "working on 'b'" in err
    real, seen = datasetmerge.compare, []

    def spy(paths):
        seen.extend(busy_dataset(p.name) for p in paths)
        return real(paths)

    monkeypatch.setattr(datasetmerge, "compare", spy)
    assert cli(*pair)[0] == 0 and seen == [True, True]
    assert not busy_dataset("a") and not busy_dataset("b")


def test_cli_compares_two_folders_with_one_name(cli, tmp_path):
    """The lock is per name: taking it twice must not look like another command."""
    assert cli(make(tmp_path / "x", "demo"), make(tmp_path / "y", "demo", seed=100))[0] == 0


def test_cli_without_pyarrow(cli, pair, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "pyarrow.parquet", None)
    code, out, err = cli(*pair)
    assert (code, out) == (2, "") and err.startswith("error: comparing needs LeRobot's packages")
