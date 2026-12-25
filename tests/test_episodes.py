"""The read-only view of a recorded dataset's episodes."""

from __future__ import annotations

import hashlib
import json

import numpy as np
import pytest

from armlab import episodes
from tests.episode_fixture import FPS, JOINTS, make_dataset


@pytest.fixture
def root(tmp_path):
    return make_dataset(tmp_path / "ds")


def edit_info(root, **changes):
    path = root / "meta/info.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | changes))


def test_list_is_paged_and_marks_known_timing_problems(root):
    page = episodes.list_episodes(root, offset=1, limit=1)
    assert (page["total"], page["offset"], page["fps"]) == (3, 1, FPS)
    assert page["cameras"] == ["front", "wrist"] and page["quality_known"] is True
    assert page["episodes"] == [
        {"index": 1, "length": 30, "duration_s": 1.0, "task": "task 1", "problems": ["timing"]}
        | {"success": None}
    ]


def test_without_a_sidecar_quality_is_unknown_not_good(tmp_path):
    page = episodes.list_episodes(make_dataset(tmp_path / "old", sidecar=False))
    assert page["quality_known"] is False
    assert all(e["problems"] == [] for e in page["episodes"])


def test_detail_has_only_this_episodes_joint_values(root):
    detail = episodes.episode_detail(root, 1)
    assert detail["joints"] == JOINTS and detail["length"] == 30
    assert len(detail["t"]) == len(detail["action"]) == len(detail["state"]) == 30
    assert {row[0] for row in detail["action"]} == {1.0}
    assert detail["state"][0] == [1.0, 0.5] and detail["t"][-1] == pytest.approx(29 / FPS, abs=1e-3)


def test_a_long_episode_is_thinned_but_keeps_both_ends(tmp_path):
    detail = episodes.episode_detail(make_dataset(tmp_path / "long", lengths=(1500,)), 0)
    assert len(detail["t"]) <= episodes.MAX_POINTS
    assert detail["action"][0][1] == 0.0 and detail["action"][-1][1] == 1499.0


def test_video_segment_is_the_episodes_part_of_the_shared_file(root):
    segment = episodes.video_segment(root, 1, "wrist")
    assert segment.file.name == "file-000.mp4" and "wrist" in str(segment.file)
    assert (segment.start, segment.end, segment.frames) == (20 / FPS, 50 / FPS, 30)


@pytest.mark.parametrize("index", [-1, 3])
def test_unknown_episode_and_camera_are_refused(root, index):
    with pytest.raises(episodes.EpisodeError):
        episodes.episode_detail(root, index)
    with pytest.raises(episodes.EpisodeError, match="camera"):
        episodes.video_segment(root, 0, "../front")


@pytest.mark.parametrize(
    "template",
    ["../outside-{chunk_index}{file_index}{video_key}.mp4", "/etc/hosts", "{video_key.x}"],
)
def test_a_video_path_outside_the_dataset_is_refused(root, template):
    (root.parent / "outside-00observation.images.front.mp4").write_bytes(b"x")
    edit_info(root, video_path=template)
    with pytest.raises(episodes.EpisodeError):
        episodes.video_segment(root, 0, "front")


def test_a_damaged_file_names_the_reason_and_leaves_the_rest(root):
    (root / "data/chunk-000/file-000.parquet").write_bytes(b"broken")
    assert episodes.list_episodes(root)["total"] == 3
    with pytest.raises(episodes.EpisodeError, match="data file"):
        episodes.episode_detail(root, 0)
    assert episodes.video_segment(root, 0, "front").frames == 20
    (root / "videos/observation.images.front/chunk-000/file-000.mp4").unlink()
    with pytest.raises(episodes.EpisodeError, match="video file is missing"):
        episodes.video_segment(root, 0, "front")


def test_another_format_version_says_so(root):
    edit_info(root, codebase_version="v2.1")
    with pytest.raises(episodes.EpisodeError, match="v2.1"):
        episodes.list_episodes(root)


def test_an_episode_table_that_cannot_be_read_is_an_error_not_an_empty_list(root):
    (root / "meta/episodes/chunk-000/file-000.parquet").write_bytes(b"broken")
    with pytest.raises(episodes.EpisodeError):
        episodes.list_episodes(root)


def test_a_missing_video_shows_in_the_list_and_nan_joints_become_gaps(root):
    import pyarrow as pa
    import pyarrow.parquet as pq

    data = root / "data/chunk-000/file-000.parquet"
    rows = pq.read_table(data).to_pylist()
    rows[0]["action"] = [float("nan"), 1.0]
    pq.write_table(pa.Table.from_pylist(rows), data)
    assert episodes.episode_detail(root, 0)["action"][0] == [None, 1.0]
    (root / "videos/observation.images.wrist/chunk-000/file-000.mp4").unlink()
    assert "missing_file" in episodes.list_episodes(root)["episodes"][0]["problems"]


def edit_table(path, change):
    import pyarrow as pa
    import pyarrow.parquet as pq

    pq.write_table(
        pa.Table.from_pylist([change(row) for row in pq.read_table(path).to_pylist()]), path
    )


def test_full_rows_match_the_thinned_ones(tmp_path):
    root = make_dataset(tmp_path / "long", lengths=(10, 1500))
    thin = episodes.episode_detail(root, 1)
    rows = np.frombuffer(episodes.episode_frames(root, 1), "<f4").reshape(1500, 1 + 2 * 2)
    assert thin["length"] == 1500
    for t, action, state in zip(thin["t"], thin["action"], thin["state"], strict=True):
        frame = round(t * FPS)
        assert rows[frame].tolist() == pytest.approx([t, *action, *state], abs=1e-3)
    assert rows[:, 2].tolist() == list(range(1500))  # every frame, in order


def test_a_value_that_is_not_a_number_stays_one_in_the_full_rows(root):
    def spoil(row):
        return row | {"action": [float("nan"), 1.0]} if row["timestamp"] == 0 else row

    edit_table(root / "data/chunk-000/file-000.parquet", spoil)
    rows = np.frombuffer(episodes.episode_frames(root, 0), "<f4").reshape(20, 5)
    assert np.isnan(rows[0][1]) and rows[0][2] == 1.0


@pytest.mark.parametrize("read", ["episode_frames", "episode_detail"])
def test_frames_of_another_size_than_the_joints_are_refused(root, read):
    edit_table(
        root / "data/chunk-000/file-000.parquet",
        lambda row: row | {"observation.state": [1.0, 2.0, 3.0]},
    )
    with pytest.raises(episodes.EpisodeError, match="joint"):
        getattr(episodes, read)(root, 0)


def test_the_list_names_what_the_recording_found(root):
    side = {
        "source": "sim",
        "episodes": [
            {"index": 0, "timing_ok": True, "still_joints": JOINTS, "sim": {"success": False}},
            {"index": 1, "timing_ok": True, "still_joints": ["gripper.pos"]},
            {"index": 2, "timing_ok": True, "still_joints": [], "sim": {"success": True}},
        ],
    }
    (root / "meta/armlab.json").write_text(json.dumps(side))
    found = episodes.list_episodes(root)["episodes"]
    assert [e["problems"] for e in found] == [["arm_still", "gripper_still"], ["gripper_still"], []]
    assert [e["success"] for e in found] == [False, None, True]


@pytest.mark.parametrize("entries", [None, 3, [None, 7, {}, {"index": "0"}, {"index": 0}]])
def test_a_damaged_sidecar_only_loses_its_own_findings(root, entries):
    (root / "meta/armlab.json").write_text(json.dumps({"episodes": entries}))
    assert [e["problems"] for e in episodes.list_episodes(root)["episodes"]] == [[], [], []]


def test_a_simulated_episode_says_how_its_gripper_was_turned(root):
    assert episodes.episode_detail(root, 0)["gripper_turn"] == 0
    side = {"source": "sim", "sim": {"scene": "cube", "scene_id": "x", "gripper_turn": 90}}
    (root / "meta/armlab.json").write_text(json.dumps(side))
    assert episodes.episode_detail(root, 0)["gripper_turn"] == 90


def test_a_mock_recording_says_that_there_is_nothing_to_show(tmp_path):
    from armlab.recording import mock_dataset_factory

    dataset = mock_dataset_factory()(tmp_path / "mock", "local/mock", "task", 30)
    dataset._write_info()
    with pytest.raises(episodes.EpisodeError, match="mock arm"):
        episodes.list_episodes(tmp_path / "mock")


@pytest.mark.parametrize("change", [{"length": None}, {"episode_index": None}, {"length": 0}])
def test_a_damaged_row_of_the_table_is_an_error_with_a_reason(root, change):
    edit_table(root / "meta/episodes/chunk-000/file-000.parquet", lambda row: row | change)
    with pytest.raises(episodes.EpisodeError, match="table is damaged"):
        episodes.list_episodes(root)


def test_a_table_without_episode_numbers_is_an_error_with_a_reason(root):
    edit_table(
        root / "meta/episodes/chunk-000/file-000.parquet",
        lambda row: {k: v for k, v in row.items() if k != "episode_index"},
    )
    with pytest.raises(episodes.EpisodeError, match="table is damaged"):
        episodes.list_episodes(root)


@pytest.mark.parametrize("fps", [float("inf"), float("nan"), 0, "30", True, None])
def test_a_frame_rate_that_cannot_be_is_refused(root, fps):
    edit_info(root, fps=fps)
    with pytest.raises(episodes.EpisodeError, match="info.json"):
        episodes.list_episodes(root)


def test_a_path_that_would_fill_the_memory_is_refused(root):
    edit_info(root, video_path="videos/{chunk_index:0999999999d}.mp4")
    with pytest.raises(episodes.EpisodeError, match="cannot be used"):
        episodes.video_segment(root, 0, "front")


def test_reading_and_cutting_change_nothing_in_the_dataset(root, tmp_path):
    from armlab.clips import encode

    def content():
        return {
            str(p.relative_to(root)): (
                p.stat().st_mtime_ns,
                hashlib.sha256(p.read_bytes()).hexdigest(),
            )
            for p in sorted(root.rglob("*"))
            if p.is_file()
        }

    before = content()
    episodes.list_episodes(root)
    episodes.episode_detail(root, 1)
    episodes.episode_frames(root, 1)
    encode(episodes.video_segment(root, 1, "front"), tmp_path / "clip.mp4")
    assert content() == before


def test_a_table_that_lies_outside_the_dataset_is_refused(root, tmp_path):
    table = root / "meta/episodes/chunk-000/file-000.parquet"
    table.rename(tmp_path / "outside.parquet")
    try:
        table.symlink_to(tmp_path / "outside.parquet")
    except OSError:
        pytest.skip("this computer makes no links")
    with pytest.raises(episodes.EpisodeError, match="cannot be used"):
        episodes.list_episodes(root)


def test_a_link_to_itself_is_a_missing_file(root):
    video = root / "videos/observation.images.front/chunk-000/file-000.mp4"
    video.unlink()
    try:
        video.symlink_to(video)
    except OSError:
        pytest.skip("this computer makes no links")
    assert "missing_file" in episodes.list_episodes(root)["episodes"][0]["problems"]
    with pytest.raises(episodes.EpisodeError):
        episodes.video_segment(root, 0, "front")


@pytest.mark.parametrize("fps", [1e-320, 0.5, 5000])
def test_a_frame_rate_out_of_reason_is_refused(root, fps):
    edit_info(root, fps=fps)
    with pytest.raises(episodes.EpisodeError, match="info.json"):
        episodes.list_episodes(root)


@pytest.mark.parametrize("time", [float("nan"), float("inf"), None])
@pytest.mark.parametrize("read", ["episode_frames", "episode_detail"])
def test_a_frame_without_a_time_is_an_error_with_a_reason(root, read, time):
    edit_table(
        root / "data/chunk-000/file-000.parquet",
        lambda row: row | {"timestamp": time} if row["timestamp"] == 0 else row,
    )
    with pytest.raises(episodes.EpisodeError, match="damaged"):
        getattr(episodes, read)(root, 0)


def test_frames_that_are_missing_are_not_passed_over(root):
    """The charts and the video would show different moments."""
    path = root / "data/chunk-000/file-000.parquet"
    import pyarrow as pa
    import pyarrow.parquet as pq

    pq.write_table(pa.Table.from_pylist(pq.read_table(path).to_pylist()[1:]), path)
    with pytest.raises(episodes.EpisodeError, match="19 frames instead of 20"):
        episodes.episode_detail(root, 0)


def test_an_episode_too_long_to_show_is_refused_before_it_is_read(root, monkeypatch):
    monkeypatch.setattr(episodes, "MAX_FRAMES", 25)
    assert episodes.episode_detail(root, 0)["length"] == 20
    with pytest.raises(episodes.EpisodeError, match="too long"):
        episodes.episode_detail(root, 1)


def test_columns_that_are_not_needed_are_not_read(root, monkeypatch):
    import pyarrow.parquet as pq

    edit_table(
        root / "meta/episodes/chunk-000/file-000.parquet",
        lambda row: row | {"stats/x": [1.0], "blob": b"x" * 1000},
    )
    asked, real = [], pq.ParquetFile.iter_batches
    monkeypatch.setattr(
        pq.ParquetFile,
        "iter_batches",
        lambda *a, **k: (asked.extend(k["columns"]), real(*a, **k))[1],
    )
    assert episodes.list_episodes(root)["total"] == 3
    assert "blob" not in asked and "stats/x" not in asked and "length" in asked


def test_a_table_that_is_too_large_is_refused_before_it_is_read(root, monkeypatch):
    import pyarrow.parquet as pq

    edit_table(
        root / "meta/episodes/chunk-000/file-000.parquet",
        lambda row: row | {"tasks": ["x" * 5000 + str(row["episode_index"])]},
    )
    episodes.list_episodes(root)
    monkeypatch.setattr(episodes, "MAX_TABLE_BYTES", 4000)
    read = []
    monkeypatch.setattr(pq.ParquetFile, "iter_batches", lambda *_a, **_k: read.append(1) or [])
    with pytest.raises(episodes.EpisodeError, match="damaged"):
        episodes.list_episodes(root)
    assert not read


def test_joint_data_that_is_too_large_is_refused_before_it_is_read(root, monkeypatch):
    import pyarrow.parquet as pq

    real = pq.read_table
    monkeypatch.setattr(episodes, "MAX_DATA_BYTES", 100)
    monkeypatch.setattr(
        pq,
        "read_table",
        lambda file, **k: (
            pytest.fail("it was read") if "timestamp" in k["columns"] else real(file, **k)
        ),
    )
    with pytest.raises(episodes.EpisodeError, match="damaged"):
        episodes.episode_frames(root, 0)


def test_a_table_that_grows_when_it_is_read_is_refused(root, monkeypatch):
    """The same long words in every row take little room in the file, but not in memory."""
    edit_table(
        root / "meta/episodes/chunk-000/file-000.parquet", lambda row: row | {"tasks": ["x" * 9000]}
    )
    episodes.list_episodes(root)
    monkeypatch.setattr(episodes, "MAX_TABLE_BYTES", 15_000)  # one row fits, all three do not
    monkeypatch.setattr(episodes, "BATCH", 1)
    with pytest.raises(episodes.EpisodeError, match="damaged"):
        episodes.list_episodes(root)


def test_the_limit_holds_for_all_episode_tables_together(root, monkeypatch):
    import shutil

    table = root / "meta/episodes/chunk-000/file-000.parquet"
    edit_table(table, lambda row: row | {"tasks": [str(row["episode_index"]) * 5000]})
    monkeypatch.setattr(episodes, "MAX_TABLE_BYTES", 25_000)
    assert episodes.list_episodes(root)["total"] == 3
    shutil.copy(table, table.with_name("file-001.parquet"))
    with pytest.raises(episodes.EpisodeError, match="damaged"):
        episodes.list_episodes(root)


def test_the_list_opens_at_the_page_of_an_episode(root):
    def around(index):
        page = episodes.list_episodes(root, around=index, limit=2)
        return page["offset"], [e["index"] for e in page["episodes"]]

    assert around(0) == around(1) == (0, [0, 1])
    assert around(2) == (2, [2])
    assert around(99) == (0, [0, 1])  # not there: the list still opens
