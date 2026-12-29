"""Run an automatic simulated exam for one or two trained models in the background.

Loads each model in its own ``PolicyClient`` process, chooses shared free places, opens an
evaluation round (``by="exam"``), records each try into the round, and closes the round and every
model process on any exit. Never touches ``tries/<model>.json`` and never connects to an arm.
"""

from __future__ import annotations

import contextlib
import logging
import math
import threading
import time
from collections.abc import Sequence
from typing import Any

from armlab import evaluation, modelload, policymodels
from armlab.config import CameraConfig, DeviceConfig, SafetyConfig
from armlab.jobs import Stopped, sim_generate
from armlab.jobs.manager import Refused
from armlab.policy import POLICY_LOOK_S, POLICY_SECONDS, RunnableModel
from armlab.sim import scenebuild, scenefile
from armlab.sim.scene import GRIPPER_TURNS
from armlab.sim.scenefile import SceneFile

log = logging.getLogger(__name__)

MAX_MODELS = 2
MAX_PLACES = 50
FINAL_PLACES = 50
DEFAULT_LOOK_S = 2.8  # same default as the Run page
LOAD_S = 180.0
LOAD_POLL_S = 0.05
LOOK_S = sim_generate.LOOK_S
WAIT_S = sim_generate.WAIT_S
CONNECTED = sim_generate.CONNECTED


def arm_connected(port: int) -> bool:
    """Whether a running agent has an arm connected."""
    return sim_generate.arm_connected(port)


def unavailable() -> str | None:
    """What has to be installed first."""
    from armlab import config

    if not config.sim_available():
        return config.SIM_INSTALL
    return None


def _checked_range(name: str, value: Any, bounds: tuple[float, float]) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"{name} must be a number")
    low, high = bounds
    if not low <= value <= high:
        raise ValueError(f"{name} must be from {low:g} to {high:g}")
    return float(value)


def request(
    device: DeviceConfig,
    *,
    models: Sequence[str],
    scene: str,
    file: SceneFile | None,
    places: int = 20,
    seconds: float,
    look_every_s: float = DEFAULT_LOOK_S,
    final: bool = False,
    gripper_turn: int = 0,
    port: int,
    title: str | None = None,
    safety: SafetyConfig | None = None,
    training_exam_seeds: dict[str, int | None] | None = None,
) -> dict[str, Any]:
    """Validate and snapshot everything the exam job needs. No seed argument is accepted."""
    if not isinstance(models, list | tuple) or not 1 <= len(models) <= MAX_MODELS:
        raise ValueError(f"Choose 1 to {MAX_MODELS} models.")
    if any(not isinstance(m, str) for m in models):
        raise ValueError("models must be ids")
    if len(set(models)) != len(models):
        raise ValueError("models must be different from each other")
    if type(places) is not int or not 1 <= places <= MAX_PLACES:
        raise ValueError(f"places must be from 1 to {MAX_PLACES}")
    if not isinstance(final, bool):
        raise ValueError("final must be true or false")
    if final and places != FINAL_PLACES:
        raise ValueError(f"A final test always uses {FINAL_PLACES} places.")
    if gripper_turn not in GRIPPER_TURNS:
        raise ValueError(f"The gripper turn must be one of {GRIPPER_TURNS}.")
    if device.loop.teleop_hz != 60:
        raise ValueError("simulation tests need loop.teleop_hz 60")
    sec = _checked_range("seconds", seconds, POLICY_SECONDS)
    look = _checked_range("look_every_s", look_every_s, POLICY_LOOK_S)

    setup = scenebuild.setup(scene, file)
    if not device.cameras:
        raise ValueError("the device has no camera")
    for cam_name, camera in device.cameras.items():
        if camera.path not in setup.cameras:
            raise ValueError(f"camera {cam_name!r}: unsupported simulated path {camera.path!r}")

    known = modelload.trained()
    chosen: list[dict[str, str]] = []
    for run_id in models:
        if run_id not in known:
            raise KeyError(f"model {run_id}")
        run = known[run_id]
        found = modelload.here(run)
        if found is None:
            raise Refused("Download this model first.")
        if problems := policymodels.device_problems(found, device):
            raise ValueError(problems[0])
        label = f"{run['dataset']} · {run['spec']['steps']} steps"
        chosen.append({"id": run_id, "name": label, "revision": run["output_revision"]})

    raw_title = f"{scene} · {'final test' if final else 'test'}" if title is None else title.strip()
    if not 1 <= len(raw_title) <= 80:
        raise ValueError("title must be 1 to 80 characters")

    effective = SafetyConfig() if safety is None else safety
    seen_seeds = (
        None
        if training_exam_seeds is None
        else {entry["id"]: training_exam_seeds.get(entry["id"]) for entry in chosen}
    )
    return {
        "title": raw_title,
        "scene": scene,
        "scene_id": setup.scene_id(),
        "file": None if file is None else scenefile.content(file),
        "gripper_turn": gripper_turn,
        "places": places,
        "seconds": sec,
        "look_every_s": look,
        "final": final,
        "models": chosen,
        "robot": device.robot.model_dump(mode="json"),
        "cameras": {n: c.model_dump(mode="json") for n, c in device.cameras.items()},
        "max_speed": effective.policy_max_speed,
        "joint_margin_deg": effective.joint_margin_deg,
        "training_exam_seeds": seen_seeds,
        "port": port,
    }


def _open_model(entry: dict[str, Any], found: dict[str, Any]) -> RunnableModel:
    return policymodels.runnable(entry["id"], entry["name"], found)


def _used_final_seeds(existing: list[evaluation.Round]) -> set[int]:
    used: set[int] = set()
    for round_ in existing:
        if round_.by != "exam" or not round_.final:
            continue
        for item in round_.plan:
            if item.seed is not None:
                used.add(item.seed)
        for row in round_.tries:
            if row.seed is not None:
                used.add(row.seed)
    return used


def _summary(round_: evaluation.Round, done: int, total: int) -> tuple[dict[str, Any], str]:
    counts = evaluation.results(round_) or {}
    parts = [
        f"{round_.names[mid]} {counts[mid]['worked']}/{counts[mid]['total']}"
        for mid in round_.models
        if mid in counts
    ]
    detail = f": {', '.join(parts)}" if parts else ""
    message = f"{done} of {total} tries{detail}"
    result = {
        "round": round_.id,
        "done": done,
        "total": total,
        "models": counts,
        "message": message,
    }
    return result, message


def _close_round_safely(round_: evaluation.Round | None) -> None:
    if round_ is None:
        return
    try:
        evaluation.close(round_.id, by="exam")
    except Exception:  # noqa: BLE001
        log.exception("could not close exam round %s", round_.id)


def run(params: dict[str, Any], ctx) -> dict[str, Any]:
    from armlab.sim.exam import ANSWER_S as EXAM_ANSWER_S
    from armlab.sim.exam import Exam, ModelFailed

    cancelled: threading.Event = ctx.stop_when_asked()
    phase, looked = "loading models", -math.inf
    fraction: float | None = 0.0

    def progress(text: str) -> None:
        ctx.progress(fraction, text)

    def between() -> None:
        """Stop when asked; pause while an arm is connected without sending questions."""
        nonlocal looked
        if cancelled.is_set():
            raise Stopped("cancelled")
        if time.monotonic() - looked < LOOK_S:
            return
        while arm_connected(params["port"]):
            progress(CONNECTED)
            if cancelled.wait(WAIT_S):
                raise Stopped("cancelled")
        looked = time.monotonic()
        progress(phase)

    # Check revisions before starting any model process.
    manifests: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for entry in params["models"]:
        found = policymodels.read(entry["id"])
        if found is None:
            raise Stopped(
                "failed",
                f'Model "{entry["name"]}" is no longer downloaded.',
                {"error_kind": "load_failed"},
            )
        if found["revision"] != entry["revision"]:
            raise Stopped(
                "failed",
                f'Model "{entry["name"]}" changed after the test was queued.',
                {"error_kind": "load_failed"},
            )
        manifests.append((entry, found))

    file = None if params.get("file") is None else scenefile.validate(params["file"])
    if scenebuild.setup(params["scene"], file).scene_id() != params["scene_id"]:
        raise Stopped(
            "failed",
            f'Scene "{params["scene"]}" changed after the test was queued.',
            {"error_kind": "other"},
        )
    cameras = {name: CameraConfig(**cfg) for name, cfg in params["cameras"].items()}
    models: dict[str, RunnableModel] = {}
    exam: Exam | None = None
    round_: evaluation.Round | None = None
    done = 0
    total = params["places"] * len(manifests)

    try:
        between()
        progress(phase)
        for entry, found in manifests:
            models[entry["id"]] = _open_model(entry, found)

        # Wait for all model processes to become ready within LOAD_S (excluding arm-connected wait).
        active_s = 0.0
        last_check = time.monotonic()
        while True:
            before_pause = time.monotonic()
            between()
            paused_s = time.monotonic() - before_pause
            now_mono = time.monotonic()
            active_s += max(0.0, (now_mono - last_check) - paused_s)
            last_check = now_mono

            ready = True
            for model in models.values():
                status = model.client.status(time.perf_counter())
                if status.state == "failed":
                    why = status.message or "could not be loaded"
                    raise Stopped(
                        "failed",
                        f'Model "{model.name}" failed to load: {why}',
                        {"error_kind": "load_failed"},
                    )
                if status.state == "closed":
                    raise Stopped(
                        "failed",
                        f'Model "{model.name}" stopped while loading.',
                        {"error_kind": "load_failed"},
                    )
                if status.state != "ready":
                    ready = False
            if ready:
                break
            if active_s >= LOAD_S:
                raise Stopped(
                    "failed",
                    f"A model did not load within {LOAD_S:g} seconds.",
                    {"error_kind": "load_failed"},
                )
            if cancelled.wait(LOAD_POLL_S):
                raise Stopped("cancelled")

        phase = "choosing places"
        progress(phase)
        between()

        existing, broken = evaluation.rounds()
        if params["final"] and broken:
            raise Stopped(
                "failed",
                f"Cannot start a final test while {len(broken)} round file(s) cannot be read.",
                {"error_kind": "other"},
            )
        used = _used_final_seeds(existing) if params["final"] else set()
        wanted = params["places"]
        candidate_count = max(wanted * 10, wanted + 200)
        candidates = evaluation.exam_seeds(candidate_count, final=params["final"], used=used)

        exam = Exam(
            scene=params["scene"],
            file=file,
            cameras=cameras,
            gripper_turn=params["gripper_turn"],
            max_speed=params["max_speed"],
            max_relative_target=params["robot"]["max_relative_target"],
            joint_margin_deg=params["joint_margin_deg"],
            between=between,
        )
        starts = [models[entry["id"]].start for entry, _ in manifests]
        chosen_seeds = exam.places(starts, candidates, wanted)

        spec = evaluation.RoundSpec(
            title=params["title"],
            target="sim",
            by="exam",
            seconds=params["seconds"],
            look_every_s=params["look_every_s"],
            blind=False,
            scene=evaluation.Scene(
                name=params["scene"],
                scene_id=params["scene_id"],
                gripper_turn=params["gripper_turn"],
            ),
            models=[entry["id"] for entry, _ in manifests],
            names={entry["id"]: entry["name"] for entry, _ in manifests},
            places=list(range(1, wanted + 1)),
        )
        start_area = evaluation.scene_start_area(params["scene"], file)
        round_ = evaluation.create(
            spec,
            seeds=chosen_seeds,
            answer_ms=round(EXAM_ANSWER_S * 1000, 1),
            job=ctx.record["id"],
            final=params["final"],
            max_speed=params.get("max_speed"),
            joint_margin_deg=params.get("joint_margin_deg"),
            start_area=start_area,
            training_exam_seeds=params.get("training_exam_seeds"),
        )
        ctx.log(f"simulation test round {round_.id}: {total} tries on {params['scene']}")

        for item in round_.plan:
            fraction = done / total
            phase = f"{done} of {total} tries"
            progress(phase)
            between()
            assert item.seed is not None
            res = exam.run(
                models[item.model],
                seed=item.seed,
                seconds=params["seconds"],
                look_every_s=params["look_every_s"],
            )
            round_ = evaluation.note(round_.id, item.n, res, by="exam")
            done += 1
            outcome = "worked" if res.worked else f"failed ({res.why})"
            ctx.log(
                f"try {done}/{total} ({round_.names[item.model]}, place {item.place}): {outcome}"
            )

        result, message = _summary(round_, done, total)
        ctx.log(message)
        return result
    except Stopped as exc:
        _close_round_safely(round_)
        kind = (
            "cancelled"
            if exc.state == "cancelled"
            else (exc.result.get("error_kind") if isinstance(exc.result, dict) else None) or "other"
        )
        if round_ is not None:
            result, summary = _summary(evaluation.read(round_.id), done, total)
            detail = " ".join(filter(None, (str(exc), summary)))
            raise Stopped(exc.state, detail, {**result, "error_kind": kind}) from None
        raise Stopped(exc.state, str(exc), {"error_kind": kind}) from None
    except ModelFailed as exc:
        _close_round_safely(round_)
        if round_ is not None:
            result, summary = _summary(evaluation.read(round_.id), done, total)
            detail = " ".join(filter(None, (str(exc), summary)))
            raise Stopped("failed", detail, {**result, "error_kind": "model_stopped"}) from None
        raise Stopped(
            "failed", str(exc) or type(exc).__name__, {"error_kind": "model_stopped"}
        ) from None
    except (ValueError, RuntimeError) as exc:
        _close_round_safely(round_)
        if round_ is not None:
            result, summary = _summary(evaluation.read(round_.id), done, total)
            detail = " ".join(filter(None, (str(exc), summary)))
            raise Stopped("failed", detail, {**result, "error_kind": "other"}) from None
        raise Stopped("failed", str(exc) or type(exc).__name__, {"error_kind": "other"}) from None
    except BaseException:
        _close_round_safely(round_)
        raise
    finally:
        _close_round_safely(round_)
        if exam is not None:
            try:
                exam.close()
            except Exception:  # noqa: BLE001
                log.exception("could not close simulation test renderer")
        for model in models.values():
            with contextlib.suppress(Exception):
                model.client.close()
