"""Whether recorded datasets can be merged into one, and every reason why not.

LeRobot trains on one dataset, so recordings are trained together by merging them, which needs
the same frame rate, robot and features. ``compare`` only reads: it converts nothing and writes
nothing, not even the result of the check it runs.

Adapted from hashtag-robotics-app (fcb8e7c), with permission of its author.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from armlab import datasets_tools, episodechecks
from armlab.recording import read_sidecar
from armlab.transfer_files import MIXED, SOURCES

CAMERA = "observation.images."
JOINTS = (episodechecks.ACTION, episodechecks.STATE)
# How a video was encoded: the only part of its info that LeRobot lets differ in a merge.
ENCODER = {
    f"video.{name}"
    for name in ("g", "crf", "preset", "fast_decode", "extra_options", "video_backend")
}
VIDEO_WORDS = {
    "video.codec": "video codecs",
    "video.pix_fmt": "pixel formats",
    "video.fps": "video frame rates",
}
MUCH_LARGER = 5
MAX_TASKS = 10  # shown in the message: an imported dataset may have hundreds


class CompareError(ValueError):
    """The datasets cannot be compared at all (one is unreadable or named twice)."""


@dataclass
class Summary:
    name: str
    path: str
    episodes: int | None
    frames: int | None
    fps: int | float | None
    robot_type: str | None
    cameras: dict[str, str]  # name -> "640x480"
    source: str | None  # None: not recorded, which is not the same as "real"


@dataclass
class Comparison:
    datasets: list[Summary]
    # Both: {"code", "message", "datasets"}, with the names of the datasets it is about
    blockers: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.blockers

    @property
    def episodes(self) -> int:
        return sum(d.episodes or 0 for d in self.datasets)

    @property
    def frames(self) -> int:
        return sum(d.frames or 0 for d in self.datasets)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "episodes": self.episodes,
            "frames": self.frames,
            "datasets": [asdict(d) for d in self.datasets],
            "blockers": self.blockers,
            "warnings": self.warnings,
        }


@dataclass
class Dataset:
    """What one dataset says about itself. Fields of a wrong type are in ``unusable`` only."""

    name: str
    path: Path
    info: dict[str, Any]
    side: dict[str, Any]
    unusable: dict[str, Any] = field(default_factory=dict)  # "features.action" -> its value
    features: dict[str, dict] = field(default_factory=dict)
    episodes: int | None = None
    frames: int | None = None
    source: str | None = None
    look: str | None = None  # of the simulated scene, in words
    calibration: str | None = None
    tasks: list[str] = field(default_factory=list)
    lengths: dict[int, int] = field(default_factory=dict)  # episode -> frames
    prints: dict[int, str] | None = None  # episode -> fingerprint; None: could not be read

    @property
    def simulated(self) -> bool:
        return self.source in ("sim", "mock")


def compare(paths: list[Path]) -> Comparison:
    """Compare closed datasets. ImportError without pyarrow and av; CompareError when there is
    nothing to compare. The caller makes sure that nobody is writing to them."""
    return inspect(paths)[1]


def inspect(paths: list[Path]) -> tuple[list[Dataset], Comparison]:
    """``compare``, and what was read of each dataset on the way."""
    import av  # noqa: F401 - without it every video would look damaged
    import pyarrow.parquet  # noqa: F401

    paths = [Path(p).absolute() for p in paths]
    if len(paths) < 2:
        raise CompareError("choose at least two datasets")
    _refuse_repeated(paths)
    datasets = _open(paths)
    result = Comparison([])
    for dataset in datasets:
        _check(dataset, result)
    result.datasets = [_summary(d) for d in datasets]
    _compare_general(datasets, result)
    _compare_features(datasets, result)
    _compare_calibration(datasets, result)
    _compare_episodes(datasets, result)
    _compare_contents(datasets, result)
    return datasets, result


# ---------------------------------------------------------------- reading one dataset


def _refuse_repeated(paths: list[Path]) -> None:
    for i, path in enumerate(paths):
        for other in paths[:i]:
            try:
                same = other.samefile(path)  # also through a link, or in other upper/lower case
            except OSError:
                continue  # missing: reported when it is opened
            if same:
                raise CompareError(f"{other} and {path} are the same dataset")


def _open(paths: list[Path]) -> list[Dataset]:
    # The folder's own name also for "." and ".."; a link keeps the name it was given.
    names = [os.path.basename(os.path.abspath(p)) for p in paths]
    folders = [name.casefold() for name in names]
    found, unreadable = [], []
    for path, name in zip(paths, names, strict=True):
        info = datasets_tools._read_json(path / datasets_tools.INFO)
        if info is None:
            unreadable.append(str(path))
            continue
        if folders.count(name.casefold()) > 1:
            name = str(path)
        found.append(_describe(Dataset(name, path, info, read_sidecar(path))))
    if unreadable:
        raise CompareError(
            f"{datasets_tools.INFO} is missing or unreadable in {', '.join(unreadable)}"
        )
    return found


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _count(value: Any) -> int | None:
    return value if _is_number(value) and isinstance(value, int) and value >= 0 else None


def _describe(d: Dataset) -> Dataset:
    fps = d.info.get("fps")
    if not (_is_number(fps) and 0 < fps < float("inf")):
        d.unusable["fps"] = fps
    if not isinstance(d.info.get("robot_type"), (str, type(None))):
        d.unusable["robot_type"] = d.info["robot_type"]
    if not isinstance(d.info.get("codebase_version"), str):
        d.unusable["codebase_version"] = d.info.get("codebase_version")
    features = d.info.get("features")
    if not isinstance(features, dict) or not features:
        d.unusable["features"] = features
        features = {}
    for key, feature in features.items():
        problems = _feature_problems(feature)
        d.unusable.update({f"features.{key}{part}": value for part, value in problems.items()})
        if not problems:
            d.features[key] = feature
    d.episodes = _count(d.info.get("total_episodes"))
    d.frames = _count(d.info.get("total_frames"))
    source = d.side.get("source")
    d.source = source if isinstance(source, str) and source in (*SOURCES, MIXED) else None
    d.look = _looks(d.side)
    calibration = d.side.get("calibration")
    follower = calibration.get("follower") if isinstance(calibration, dict) else None
    d.calibration = follower if isinstance(follower, str) and follower else None
    return d


def _look(sim: Any) -> str | None:
    """How a simulated scene looks; None: the record does not say."""
    if not isinstance(sim, dict):
        return None
    if "file" not in sim:
        return "built-in" if sim.get("scene_id") and isinstance(sim["scene_id"], str) else None
    file = sim["file"] if isinstance(sim["file"], dict) else {}
    table = file.get("table") if isinstance(file.get("table"), dict) else {}
    look, material = file.get("look"), table.get("material")
    if not all(isinstance(word, str) and word for word in (look, material)):
        return None
    color = table.get("color")
    on = color if isinstance(color, str) and color else material
    if (own := file.get("light")) is None:
        return f"{look} light on {on}"
    # It has no name: a few letters tell two apart.
    text = json.dumps([look, own], sort_keys=True, default=str)
    return f"own light {hashlib.sha256(text.encode()).hexdigest()[:4]} on {on}"


def _looks(side: dict[str, Any]) -> str | None:
    merged = side.get("merged")
    parts = merged.get("sources") if isinstance(merged, dict) else [side]
    parts = [p for p in parts if isinstance(p, dict)] if isinstance(parts, list) else []
    found = {_look(p.get("sim")) for p in parts} - {None}
    return " and ".join(sorted(found)) or None


def _versions(side: dict[str, Any]) -> dict[str, set[str]]:
    """The ids of each simulated scene, by its name if it is built in, else by its file."""
    merged = side.get("merged")
    parts = merged.get("sources") if isinstance(merged, dict) else [side]
    found: dict[str, set[str]] = {}
    for part in parts if isinstance(parts, list) else []:
        sim = part.get("sim") if isinstance(part, dict) else None
        if not isinstance(sim, dict) or not isinstance(known := sim.get("scene_id"), str):
            continue
        if "file" not in sim:
            if known and isinstance(name := sim.get("scene"), str) and name:
                found.setdefault(name, set()).add(known)
        elif isinstance(sim["file"], dict):
            if known:
                file = {key: value for key, value in sim["file"].items() if key != "title"}
                if isinstance(task := file.get("task"), dict):  # its text says nothing of the look
                    file["task"] = {key: value for key, value in task.items() if key != "text"}
                found.setdefault(json.dumps(file, sort_keys=True), set()).add(known)
    return found


def _drawn_differently(datasets: list[Dataset]) -> list[Dataset]:
    """Those with a scene that is the same in another one but whose id is not."""
    versions = [_versions(d.side) for d in datasets]
    ids: dict[str, set[str]] = {}
    for one in versions:
        for file, known in one.items():
            ids.setdefault(file, set()).update(known)
    changed = {file for file, known in ids.items() if len(known) > 1}
    return [d for d, one in zip(datasets, versions, strict=True) if changed & one.keys()]


def _feature_problems(feature: Any) -> dict[str, Any]:
    if not isinstance(feature, dict):
        return {"": feature}
    dtype, shape, names = (feature.get(k) for k in ("dtype", "shape", "names"))
    problems = {}
    if not isinstance(dtype, str):
        problems[".dtype"] = dtype
    if not isinstance(shape, list) or any(_count(n) is None for n in shape):
        problems[".shape"] = shape
    if not isinstance(names, (list, dict, type(None))):
        problems[".names"] = names
    return problems


def _summary(d: Dataset) -> Summary:
    robot = d.info.get("robot_type")
    return Summary(
        name=d.name,
        path=str(d.path),
        episodes=d.episodes,
        frames=d.frames,
        fps=None if "fps" in d.unusable else d.info["fps"],
        robot_type=None if "robot_type" in d.unusable else robot,
        cameras={
            key.removeprefix(CAMERA): _size(feature)
            for key, feature in d.features.items()
            if _is_camera(key, feature)
        },
        source=d.source,
    )


def _check(d: Dataset, result: Comparison) -> None:
    """What stands in the way of using this dataset at all, and what is worth knowing."""

    def block(code: str, message: str) -> None:
        result.blockers.append(_record(code, message, [d]))

    def warn(code: str, message: str) -> None:
        result.warnings.append(_record(code, message, [d]))

    for key, value in d.unusable.items():
        block(
            "unusable_info",
            f"{d.name}: {datasets_tools.INFO} has an unusable value, "
            f'"{key}": {json.dumps(value, ensure_ascii=False)}.',
        )
    status = d.side.get("recording_status")
    record = next(
        (
            name
            for name in (datasets_tools.SIDECAR, *datasets_tools.OLD_SIDECARS)
            if (d.path / name).exists()
        ),
        None,
    )
    if record and not d.side:
        block("unreadable_record", f"{d.name}: {record} cannot be read.")
    elif record and status not in ("complete", "repaired"):
        block("not_complete", f"{d.name} was not completed (recording status: {_show(status)}).")
    if d.episodes == 0:
        block("empty", f"{d.name} has no episodes.")

    try:
        problems = datasets_tools.validate(d.path, save=False).problems
    except ImportError:
        raise
    except Exception as exc:  # noqa: BLE001 - whatever a damaged file makes it stumble over
        problems = [f"its files do not match {datasets_tools.INFO} ({type(exc).__name__})"]
    if not problems and (d.episodes is None or d.frames is None):
        problems = [f"{datasets_tools.INFO} does not count its episodes and frames"]
    for problem in problems:
        block("failed_check", f"{d.name} failed its check: {problem}")

    try:
        _read_episodes(d)
    except Exception:  # noqa: BLE001 - as above
        d.prints = None
    if d.prints is None and not problems:
        warn(
            "episodes_unread",
            f"{d.name}: its joint values could not be read, so repeated episodes are not found.",
        )
    motion = [replace(m, duplicate_of=None) for m in episodechecks.read(d.path)]
    for text in episodechecks.warnings(motion):
        warn("motion", f"{d.name}: {text}")
    first: dict[str, int] = {}
    for index, digest in (d.prints or {}).items():
        if digest in first:
            warn(
                "repeated_episodes",
                f"{d.name}: Episode {index + 1} is a copy of episode {first[digest] + 1}",
            )
        first.setdefault(digest, index)
    late = _late_episodes(d)
    if late:
        word = "episode" if len(late) == 1 else "episodes"
        warn("timing", f"{d.name} has timing problems in {word} {_ranges(late)}.")


def _late_episodes(d: Dataset) -> list[int]:
    episodes = d.side.get("episodes")
    marked = {
        _count(e.get("index"))
        for e in (episodes if isinstance(episodes, list) else [])
        if isinstance(e, dict) and e.get("timing_ok") is False
    }
    return sorted(i for i in marked if i is not None and (d.episodes is None or i < d.episodes))


def _read_episodes(d: Dataset) -> None:
    """The task texts, and the fingerprint of every episode's joint values."""
    import pyarrow.parquet as pq

    rows = []
    for file in sorted(d.path.glob("meta/episodes/chunk-*/file-*.parquet")):
        rows += pq.ParquetFile(file).read().to_pylist()
    rows.sort(key=lambda row: row["episode_index"])
    tasks = [t for row in rows for t in row.get("tasks") or [] if isinstance(t, str)]
    d.tasks = list(dict.fromkeys(tasks))
    d.lengths = {row["episode_index"]: row["length"] for row in rows}
    d.prints = _fingerprints(d.path, d.info, rows)


def episode_prints(path: Path) -> dict[int, str]:
    """The fingerprint of every episode of a dataset that passed its check, in order."""
    info = datasets_tools._read_json(path / datasets_tools.INFO)
    dataset = Dataset(path.name, path, info or {}, {})
    _read_episodes(dataset)
    return dataset.prints or {}


def _fingerprints(path: Path, info: dict, rows: list[dict]) -> dict[int, str]:
    import pyarrow.parquet as pq

    files = datasets_tools._Files(path, info)
    wanted = defaultdict(set)  # imported datasets keep many episodes in one file
    for row in rows:
        wanted[files.data_path(row)].add(row["episode_index"])
    prints = {}
    for file, episodes in wanted.items():
        table = pq.ParquetFile(file).read(columns=["episode_index", "frame_index", *JOINTS])
        frames = defaultdict(list)
        for row in table.to_pylist():
            if row["episode_index"] in episodes:
                frames[row["episode_index"]].append(row)
        for index, found in frames.items():
            found.sort(key=lambda row: row["frame_index"])
            prints[index] = episodechecks.fingerprint(*([r[k] for r in found] for k in JOINTS))
    return dict(sorted(prints.items()))


# ---------------------------------------------------------------- wording


class _Absent:
    """A field that is not there: for LeRobot that is not the same as null."""


ABSENT = _Absent()


def _record(code: str, message: str, datasets: list[Dataset]) -> dict[str, Any]:
    return {"code": code, "message": message, "datasets": [d.name for d in datasets]}


def _show(value: Any) -> str:
    if value is None:
        return "not recorded"
    if isinstance(value, str) and value.isprintable():
        return value
    if isinstance(value, list) and all(isinstance(v, str) and v.isprintable() for v in value):
        return f"[{', '.join(value)}]"
    return json.dumps(value, ensure_ascii=False)


def _raw(value: Any) -> str:
    return "not recorded" if value is ABSENT else json.dumps(value, ensure_ascii=False)


def _show_field(value: Any) -> str:
    return _raw(value) if value is ABSENT or value is None else _show(value)


def _key(value: Any) -> str:
    """Equal for equal JSON values, whatever the order of an object's keys. 30 and 30.0 are
    equal, 1 and true are not."""
    if value is ABSENT:
        return ""

    def plain(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: plain(x) for k, x in v.items()}
        if isinstance(v, list):
            return [plain(x) for x in v]
        return int(v) if isinstance(v, float) and v.is_integer() else v

    return json.dumps(plain(value), sort_keys=True)


Values = list[tuple[Dataset, Any]]


def _groups(values: Values) -> list[tuple[Any, list[Dataset]]]:
    """Every different value once, with the datasets that have it, in the order given."""
    groups: dict[str, tuple[Any, list[Dataset]]] = {}
    for dataset, value in values:
        groups.setdefault(_key(value), (value, []))[1].append(dataset)
    return list(groups.values())


def _listing(groups: list[tuple[Any, list[Dataset]]], show: Callable[[Any], str] = _show) -> str:
    texts = [show(value) for value, _ in groups]
    if len(set(texts)) < len(texts):  # a short form must not hide the difference
        texts = [_raw(value) for value, _ in groups]
    return ", ".join(
        f"{text} ({', '.join(d.name for d in datasets)})"
        for text, (_, datasets) in zip(texts, groups, strict=True)
    )


def _differ(
    records: list[dict],
    code: str,
    what: str,
    values: Values,
    show: Callable[[Any], str] = _show,
) -> bool:
    """Add one record if the values are not all equal."""
    groups = _groups(values)
    if len(groups) > 1:
        records.append(_record(code, f"{what}: {_listing(groups, show)}.", [d for d, _ in values]))
    return len(groups) > 1


def _ranges(indices: list[int]) -> str:
    """Episode numbers as the user counts them: [0, 1, 2, 6] -> "1-3, 7"."""
    runs: list[list[int]] = []
    for index in indices:
        if runs and index == runs[-1][1] + 1:
            runs[-1][1] = index
        else:
            runs.append([index, index])
    return ", ".join(f"{a + 1}" if a == b else f"{a + 1}-{b + 1}" for a, b in runs)


# ---------------------------------------------------------------- comparing


def _compare_general(datasets: list[Dataset], result: Comparison) -> None:
    for key, what in (
        ("fps", "The frame rates differ"),
        ("robot_type", "The robot types differ"),
        ("codebase_version", "The dataset format versions differ"),
    ):
        values = [(d, d.info.get(key)) for d in datasets if key not in d.unusable]
        _differ(result.blockers, key, what, values)


def _is_camera(key: str, feature: dict) -> bool:
    return key.startswith(CAMERA) or feature["dtype"] in ("video", "image")


def _size(feature: dict) -> str:
    shape, names = feature["shape"], feature.get("names")
    if len(shape) != 3:
        return _show(shape)
    height, width = 0, 1
    if (
        isinstance(names, list)
        and len(names) == 3
        and {"height", "width"} <= {n for n in names if isinstance(n, str)}
    ):  # LeRobot also knows images with the channels first
        height, width = names.index("height"), names.index("width")
    return f"{shape[width]}x{shape[height]}"


def _fields(feature: dict) -> tuple[dict[str, Any], dict[str, Any]]:
    """A feature's own fields, and what is known of its video, as LeRobot compares them: without
    the encoder settings, and with the depth marker under one name."""
    fields = {k: v for k, v in feature.items() if k not in ("info", "video_info")}
    video: dict[str, Any] = {}
    depth = False
    info, older = feature.get("info") or {}, feature.get("video_info") or {}
    if isinstance(info, dict):
        depth = bool(info.get("is_depth_map") or info.get("video.is_depth_map"))
        markers = ("is_depth_map", "video.is_depth_map")
        video.update({k: v for k, v in info.items() if k not in ENCODER and k not in markers})
    else:
        fields["info"] = info
    if isinstance(older, dict):
        depth = depth or bool(older.get("video.is_depth_map"))
        rest = {k: v for k, v in older.items() if k != "video.is_depth_map"}
        video.update({f"video_info.{k}": v for k, v in rest.items()})
    else:
        fields["video_info"] = older
    fields["is_depth_map"] = depth
    return fields, video


def _compare_features(datasets: list[Dataset], result: Comparison) -> None:
    blockers = result.blockers
    readable = [d for d in datasets if "features" not in d.unusable]
    all_features = {d.name: d.info["features"] for d in readable}
    cameras = {
        key for d in readable for key, feature in d.features.items() if _is_camera(key, feature)
    }
    _differ(
        blockers,
        "camera_names",
        "The cameras differ",
        [(d, sorted(k for k in all_features[d.name] if k in cameras)) for d in readable],
        lambda keys: _show([k.removeprefix(CAMERA) for k in keys]) if keys else "none",
    )
    for key in dict.fromkeys(k for d in readable for k in all_features[d.name]):
        missing = [d for d in readable if key not in all_features[d.name]]
        if missing and key not in cameras:
            present = [d for d in readable if d not in missing]
            blockers.append(
                _record(
                    "feature",
                    f"The feature {_show(key)} is missing in {', '.join(d.name for d in missing)} "
                    f"(present in {', '.join(d.name for d in present)}).",
                    readable,
                )
            )
        having = [(d, d.features[key]) for d in readable if key in d.features]
        _compare_feature(key, key in cameras, having, blockers)


def _compare_feature(key: str, camera: bool, having: Values, blockers: list[dict]) -> None:
    split = [(d, feature, *_fields(feature)) for d, feature in having]
    label = _show(key.removeprefix(CAMERA))
    names = dict.fromkeys(["names", "shape", "dtype"])
    names.update(dict.fromkeys(name for _, _, fields, _ in split for name in fields))
    for name in names:
        values = [(d, fields.get(name, ABSENT)) for d, _, fields, _ in split]
        if camera and name == "shape":
            sizes = {_key(feature["shape"]): _size(feature) for _, feature in having}
            what = f"The sizes of camera {label} differ"
            _differ(blockers, "camera_size", what, values, lambda v, s=sizes: s[_key(v)])
        elif camera and name == "dtype":
            what = f"Camera {label} is stored differently"
            _differ(blockers, "camera_storage", what, values)
        elif camera:
            what = f"Camera {label} differs in {name}"
            _differ(blockers, "camera", what, values, _show_field)
        elif name == "names" and key in JOINTS:
            _differ(blockers, "joints", f"The joints of {key} differ", values, _show_field)
        else:
            if name == "shape":  # a joint more also changes the shape: that is one difference
                causes = [f.get("names", ABSENT) for _, _, f, _ in split]
                values = _unexplained(values, causes)
            what = f"The feature {label} differs in {name}"
            _differ(blockers, "feature", what, values, _show_field)
    _compare_video(camera, label, split, blockers)


def _compare_video(camera: bool, label: str, split: list[tuple], blockers: list[dict]) -> None:
    names = dict.fromkeys(["video.codec"])  # first: it says the most
    names.update(dict.fromkeys(name for *_, video in split for name in video))
    silent = {d.name for d, *_, video in split if not video}
    for name in names:
        values = [(d, video.get(name, ABSENT)) for d, *_, video in split]
        # Reported already: images have no video information, and another size or frame rate
        # is written here once more.
        causes = [[feature["dtype"]] for _, feature, *_ in split]
        for cause, (d, feature, *_) in zip(causes, split, strict=True):
            if name in ("video.height", "video.width", "video.channels"):
                cause.append(feature["shape"])
            elif name == "video.fps":
                cause.append(d.info.get("fps"))
        values = _unexplained(values, causes)
        if camera and name in VIDEO_WORDS:
            what = f"Camera {label} has different {VIDEO_WORDS[name]}"
        else:
            what = f"{'Camera' if camera else 'The feature'} {label} differs in {name}"
        code = ("camera_codec" if name == "video.codec" else "camera") if camera else "feature"
        if _differ(blockers, code, what, values, _show_field):
            # Without any information, a dataset would be named again for every field.
            split = [entry for entry in split if entry[0].name not in silent]


def _unexplained(values: Values, causes: list[Any]) -> Values:
    """The values that differ between datasets with the same cause. A difference that only
    follows from its cause, which is a blocker itself, is not reported a second time."""
    groups: dict[str, Values] = defaultdict(list)
    for entry, cause in zip(values, causes, strict=True):
        groups[_key(cause)].append(entry)
    left = {d.name for group in groups.values() if len(_groups(group)) > 1 for d, _ in group}
    return [(d, value) for d, value in values if d.name in left]


def _compare_calibration(datasets: list[Dataset], result: Comparison) -> None:
    # The same degrees are another pose after a new calibration. A simulated arm has none, and
    # a dataset that does not say where it was recorded may well be real.
    arms = [d for d in datasets if not d.simulated]
    known = [(d, d.calibration) for d in arms if d.calibration]
    what = "The follower calibrations differ"
    _differ(result.blockers, "calibration", what, known, lambda sha: _show(sha[:12]))
    unknown = [d for d in arms if not d.calibration]
    if unknown:
        names = ", ".join(d.name for d in unknown)
        result.warnings.append(
            _record(
                "calibration_unknown",
                f"The follower calibration is not recorded: {names}.",
                unknown,
            )
        )


def _compare_episodes(datasets: list[Dataset], result: Comparison) -> None:
    """The same recording in two datasets would count twice in training."""
    where: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    for position, d in enumerate(datasets):
        for index, digest in (d.prints or {}).items():
            where[digest][position].append(index)
    shared: dict[tuple[int, ...], list[dict[int, list[int]]]] = defaultdict(list)
    for places in where.values():
        if len(places) > 1:
            shared[tuple(places)].append(places)
    for positions, found in sorted(shared.items()):
        what = "episode is" if len(found) == 1 else f"{len(found)} episodes are"
        listing = ", ".join(
            f"{_ranges([i for places in found for i in places[p]])} ({datasets[p].name})"
            for p in positions
        )
        result.blockers.append(
            _record(
                "same_episodes",
                f"The same {what} in more than one dataset: {listing}.",
                [datasets[p] for p in positions],
            )
        )


def _compare_contents(datasets: list[Dataset], result: Comparison) -> None:
    warnings = result.warnings
    sized = [(d, d.episodes) for d in datasets if d.episodes]
    counts = [n for _, n in sized]
    if counts and max(counts) >= MUCH_LARGER * min(counts):
        what = f"One dataset has at least {MUCH_LARGER} times the episodes of another"
        _differ(warnings, "size", what, sized)

    texts = [(d, set(d.tasks)) for d in datasets if d.episodes]
    if any(tasks != texts[0][1] for _, tasks in texts):
        pairs = [(d, t) for d in datasets if d.episodes for t in d.tasks or [None]]
        groups = _groups(pairs)
        more = len(groups) - MAX_TASKS
        listing = _listing(
            groups[:MAX_TASKS],
            lambda t: _show(t) if t is None else json.dumps(t, ensure_ascii=False),
        )
        tail = f" and {more} more" if more > 0 else ""
        message = f"The task texts differ: {listing}{tail}."
        warnings.append(_record("tasks", message, [d for d, _ in texts]))

    what = "The datasets come from different sources"
    _differ(warnings, "source", what, [(d, d.source) for d in datasets if d.source])
    looks = [(d, d.look) for d in datasets if d.look]
    if len({look for _, look in looks}) > 1:
        listing = _listing(_groups(looks), str)
        message = f"The simulated scenes look different: {listing}. A model sees the difference."
        warnings.append(_record("look", message, [d for d, _ in looks]))
    if changed := _drawn_differently(datasets):
        names = ", ".join(d.name for d in changed)
        message = (
            "The same scene was simulated by different versions of arm-lab. Things in it may look "
            f"or move differently: {names}. A model sees the difference."
        )
        warnings.append(_record("look", message, changed))
    unknown = [d for d in datasets if d.source is None]
    if unknown and len(unknown) < len(datasets):  # old datasets never say: the table shows it
        names = ", ".join(d.name for d in unknown)
        warnings.append(
            _record(
                "source_unknown",
                f"The source (real or simulated) is not recorded: {names}.",
                unknown,
            )
        )
