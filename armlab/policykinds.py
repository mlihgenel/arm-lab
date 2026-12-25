"""Registry of model kinds that arm-lab can train and run.

Only ACT is registered today. Adding a second kind changes one place without importing heavy
runtime dependencies (LeRobot, torch) at startup.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class PolicyKind:
    name: str
    title: str
    dataset_problems: Callable[[Any], list[str]]
    model_problems: Callable[[Any, dict[str, Any]], list[str]]
    load: Callable[[str | Path, str | None], Any]


def _size(feature: Any, kinds: tuple[str, ...], length: int) -> list[int] | None:
    """The shape of a feature as LeRobot reads it, or None when it could not."""
    if not isinstance(feature, dict) or feature.get("dtype") not in kinds:
        return None
    shape = feature.get("shape")
    if not isinstance(shape, list) or len(shape) != length:
        return None
    return shape if all(type(n) is int and n > 0 for n in shape) else None


def _act_dataset_problems(info: Any) -> list[str]:
    """Why ACT cannot learn from a dataset with this ``meta/info.json`` (empty: it can). What
    LeRobot would stumble over must be found here: there it has already cost money."""
    if not isinstance(info, dict) or info.get("codebase_version") != "v3.0":
        return ["the dataset is not in the LeRobot v3.0 format"]
    problems = []
    features = info.get("features")
    features = features if isinstance(features, dict) else {}
    counts = [info.get("total_frames"), info.get("total_episodes")]
    if not all(type(n) is int and n > 0 for n in counts):
        problems.append("the dataset is empty")
    for name in ("observation.state", "action"):
        if name not in features:
            problems.append(f"the dataset has no {name}")
        elif _size(features[name], ("float32", "float64"), 1) is None:
            problems.append(f"{name} has no usable type and shape")
    extra = "observation.environment_state"  # ACT takes it when it is there
    if extra in features and _size(features[extra], ("float32", "float64"), 1) is None:
        problems.append(f"{extra} has no usable type and shape")
    sizes = []
    for name, feature in features.items():
        if not name.startswith("observation.image"):
            continue
        sizes.append(_size(feature, ("video", "image"), 3))
        names = feature.get("names") if isinstance(feature, dict) else None
        if sizes[-1] is None or not isinstance(names, list) or len(names) != 3:
            problems.append(f"{name} has no usable type, shape and names")
    if not sizes:
        problems.append("the dataset has no camera")
    elif any(size != sizes[0] for size in sizes):
        problems.append("ACT needs all cameras to record the same size")
    return problems


def _uses_act(name: str) -> bool:
    """Whether ACT reads or predicts a feature with this name."""
    fixed = ("action", "observation.state", "observation.environment_state")
    return name in fixed or name.startswith("observation.image")


def _described(shape: list[int]) -> str:
    return f"{shape[2]}x{shape[1]}" if len(shape) == 3 else f"{shape[0]} values"


def _act_model_problems(config: Any, info: dict[str, Any]) -> list[str]:
    """Why a model with this ``config.json`` cannot be trained further with a dataset that passed
    ``dataset_problems``. LeRobot itself would accept some of it and train on half of the input."""
    config = config if isinstance(config, dict) else {}
    if config.get("type") != "act" or config.get("use_peft"):
        return ["the model is not a complete ACT model"]
    inputs, outputs = config.get("input_features"), config.get("output_features")
    if not isinstance(inputs, dict) or not isinstance(outputs, dict):
        return ["the model does not say what it was trained on"]
    wanted, given = {}, {}
    for name, feature in {**inputs, **outputs}.items():
        shape = feature.get("shape") if isinstance(feature, dict) else None
        if not isinstance(shape, list) or not all(type(n) is int for n in shape):
            return ["the model does not say what it was trained on"]
        if len(shape) not in (1, 3):
            return ["the model does not say what it was trained on"]
        if _uses_act(name):
            wanted[name] = shape
    for name, feature in info["features"].items():
        if _uses_act(name):
            shape = list(feature["shape"])
            if len(shape) == 3 and feature["names"][2] in ("channel", "channels"):
                shape = [shape[2], shape[0], shape[1]]  # as LeRobot turns it for the model
            given[name] = shape
    problems = []
    for name in sorted({*wanted, *given}):
        old, new = wanted.get(name), given.get(name)
        if new is None:
            problems.append(f"the model needs {name}, and the dataset does not have it")
        elif old is None:
            problems.append(f"the model was trained without {name}")
        elif old != new:
            problems.append(
                f"{name}: the model was trained with {_described(old)}, the dataset has "
                f"{_described(new)}"
            )
    return problems


def _load_act(folder: str | Path, device: str | None = None) -> Any:
    from armlab.hw import lerobot_policy

    return lerobot_policy._load_act(Path(folder), device)


KINDS: dict[str, PolicyKind] = {
    "act": PolicyKind(
        name="act",
        title="ACT",
        dataset_problems=_act_dataset_problems,
        model_problems=_act_model_problems,
        load=_load_act,
    ),
}


def kind(name: str) -> PolicyKind:
    """Return the registered policy kind, or raise ValueError naming the known ones."""
    if isinstance(name, str) and name in KINDS:
        return KINDS[name]
    known = ", ".join(sorted(KINDS))
    raise ValueError(f"Unknown policy kind {name!r}; known kinds: {known}")
