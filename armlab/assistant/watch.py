"""What an experiment waits for: a job, a card or a training on Hugging Face. It is looked at here,
so that no model is asked while nothing happens, and the panel does not have to be open."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from armlab import evaluation, modelload, training, trainruns
from armlab.assistant.chats import Chats
from armlab.assistant.experiments import Experiment, Experiments, Step
from armlab.assistant.room import Room
from armlab.jobs import ACTIVE, Store
from armlab.jobs.manager import JobManager

log = logging.getLogger(__name__)

BEGINS_S = 60.0  # for a job to be there after its step was noted
DOWNLOADS = 3  # of one model
JOBS_S, TRAININGS_S, WAKES_S = 2.0, 60.0, 1.0  # between two looks
Run = dict[str, Any]


class Watch:
    """``jobs`` reads files of this computer; ``trainings`` asks Hugging Face and may take long.
    Each is called again and again, never twice at once. What was seen already changes nothing."""

    def __init__(
        self,
        experiments: Experiments,
        jobs: Store,
        chats: Chats,
        *,
        refresh: Callable[[str], Run],  # KeyError: there is no such training
        model_here: Callable[[Run], bool],
        download: Callable[[str], str],  # begins the job that brings a model
        scores: Callable[[str], dict[str, tuple[int, int]]],  # of a round
        tried: Callable[[str], int | None],  # places by the job of an exam; None: nobody knows
        pressing: Callable[[str, str], bool],  # whether a card of a chat is being decided now
        runs: Callable[[], tuple[list[dict[str, Any]], list[str]]],  # trainings; unreadable ones
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._lab, self._jobs, self._chats, self._clock = experiments, jobs, chats, clock
        self._refresh, self._model_here = refresh, model_here
        self._download, self._scores, self._tried = download, scores, tried
        self._pressing, self._runs = pressing, runs
        self._closed = False

    def close(self) -> None:
        """A look that goes on in its thread begins and writes nothing more."""
        self._closed = True

    def jobs(self) -> None:
        for one, step in self._open():
            if self._closed:
                return
            if step.state == "asked" or (step.kind == "training" and step.training is None):
                self._card(one, step)
            elif step.kind != "training":
                self._job(one, step)

    def trainings(self) -> None:
        for one, step in self._open():
            if self._closed:
                return
            if step.kind == "training" and step.state == "running" and step.training is not None:
                self._training(one, step, step.training)

    # ------------------------------------------------------------------ inside

    def _open(self) -> list[tuple[Experiment, Step]]:
        """Also of a paused experiment, and of one that is over: a job may end after that."""
        rows, _ = self._lab.all()
        return [
            (one, step)
            for one in rows
            for step in one.steps
            if step.ended_at is None or step.gave_up
        ]

    def _card(self, one: Experiment, step: Step) -> None:
        try:
            card = self._chats.read(step.chat or "").cards[step.card or ""]
        except KeyError:  # its chat was deleted: nobody can press it any more
            self._lab.finish(one.id, step.n, "declined", only="asked")
            self._look_for_it(one, step)
            return
        if card["outcome"] == "started" and card["job"]:
            kind = "training" if step.kind == "training" else "job"
            self._lab.began(one.id, step.n, **{kind: card["job"]})
        elif card["outcome"] == "starting":
            if step.state == "asked":  # the agent ended just then
                self._lab.began(one.id, step.n)
            self._look_for_it(one, step)
        elif card["outcome"] in ("declined", "changed"):
            self._lab.finish(one.id, step.n, "declined")

    def _look_for_it(self, one: Experiment, step: Step) -> None:
        """Its card was pressed, and does not say what came of it: the agent ended just then, or
        its chat was deleted. The record of a training is written before it is paid for."""
        if step.kind != "training" or self._pressing(step.chat or "", step.card or ""):
            return
        runs, broken = self._runs()
        found = next((run for run in runs if run.get("card") == step.card), None)
        if found is not None:
            self._lab.began(one.id, step.n, training=found["id"])
        elif not broken:
            self._lab.finish(one.id, step.n, "failed", result={"training": None, "model": None})

    def _job(self, one: Experiment, step: Step) -> None:
        if step.job is None:
            found = next((job for job in self._jobs.list() if _belongs(job, one, step)), None)
            if found is None:
                if step.ended_at is None and self._clock() - step.began_at > BEGINS_S:
                    self._lab.finish(one.id, step.n, "failed", result={"job": None})
                return
            self._lab.began(one.id, step.n, job=found["id"])
        else:
            try:
                found = self._jobs.get(step.job)
            except KeyError:
                self._lab.finish(one.id, step.n, "failed", result={"job": None})
                return
        if found["state"] in ACTIVE:
            return
        done, came = found["state"] == "done", found.get("result")
        came = came if isinstance(came, dict) else {}
        result: dict[str, Any] = {"job": found["state"]}
        made = came.get("episodes") if step.kind == "episodes" else None
        if type(made) is not int or made < 0:
            made = None
        if step.kind == "episodes":
            result |= {key: came[key] for key in ("episodes", "tries", "refused") if key in came}
        elif step.kind in ("exam", "final_exam") and done:
            result |= self._round(came.get("round"))
        elif step.kind in ("exam", "final_exam"):
            result["tried"] = self._tried(found["id"])
        if self._closed:
            return
        how = "done" if done else "failed"
        self._lab.finish(one.id, step.n, how, made=made, result=result)

    def _round(self, name: Any) -> dict[str, Any]:
        try:
            return {"round": name, "scores": self._scores(name)}
        except (KeyError, ValueError, OSError, TypeError) as exc:
            log.warning("the round of an experiment cannot be read: %s", type(exc).__name__)
            return {"round": name}  # without scores it has failed

    def _training(self, one: Experiment, step: Step, name: str) -> None:
        try:
            run = self._refresh(name)
        except KeyError:
            if not self._closed:
                self._lab.finish(one.id, step.n, "failed", result={"training": None, "model": None})
            return
        except (OSError, RuntimeError) as exc:
            log.warning("a training could not be looked at: %s", type(exc).__name__)
            return
        if self._closed:
            return
        if run["state"] not in training.FINISHED or run["output_state"] == "pending":
            return
        result = {"training": run["state"], "model": name}
        if run["output_state"] == "verified":
            here = self._model_here(run)
            jobs = [job for job in self._jobs.list() if _brings(job, name)]
            if self._closed:
                return
            if here:
                self._lab.finish(one.id, step.n, "done", result=result)
                return
            if any(job["state"] in ACTIVE for job in jobs):
                return
            if len(jobs) < DOWNLOADS:
                try:
                    self._download(name)
                except (OSError, RuntimeError) as exc:  # another command has it: later
                    log.warning("a model could not be downloaded: %s", type(exc).__name__)
                return
        self._lab.finish(one.id, step.n, "failed", result=result | {"model": None})


def _belongs(job: dict[str, Any], one: Experiment, step: Step) -> bool:
    return (job.get("params") or {}).get("experiment") == [one.id, step.n]


def _brings(job: dict[str, Any], run_id: str) -> bool:
    return job["kind"] == "pull_model" and (job.get("params") or {}).get("id") == run_id


def scores_of(round_id: str) -> dict[str, tuple[int, int]]:
    found = evaluation.results(evaluation.read(round_id)) or {}
    return {model: (row["worked"], row["total"]) for model, row in found.items()}


def tried_of(job: str) -> int | None:
    rows, broken = evaluation.rounds()
    found = next((row for row in rows if row.job == job), None)
    if found is None:
        return None if broken else 0
    return len(evaluation.counted(found))


def watching(lab: Experiments, jobs: JobManager, room: Room) -> Watch:
    trainings = training.RunStore()
    return Watch(
        lab,
        jobs.store,
        room.chats,
        refresh=trainruns.refresh,
        model_here=lambda run: modelload.here(run) is not None,
        download=lambda run_id: modelload.download(jobs, run_id),
        scores=lambda name: scores_of(name),
        tried=tried_of,
        pressing=room.pressing,
        runs=lambda: (trainings.list(), trainings.unreadable()),
    )


async def go_on(watch: Watch, lab: Experiments, room: Room, url: Callable[[], str | None]) -> None:
    """As long as the agent runs. Hugging Face may be slow, and nothing else waits for it."""

    async def again(seconds: float, work: Callable[[], Awaitable[Any]]) -> None:
        while True:
            try:
                await work()
            except Exception:
                log.exception("the watch over the experiments failed; it goes on")
            await asyncio.sleep(seconds)

    halts = room.halts()

    def halt() -> None:
        """A person stopped all while nobody was at work."""
        nonlocal halts
        if (now := room.halts()) != halts:
            lab.halt("estop" if now[0] != halts[0] else "stopped")
            halts = now

    async def wake() -> None:
        if room.halts() != halts:
            await asyncio.to_thread(halt)
        address = url()
        if address is None or not room.free:
            return
        name = await asyncio.to_thread(lab.to_wake)
        if name is not None and room.halts() == halts:  # else the next look comes first to that
            await room.wake(name, address)

    try:
        await asyncio.gather(
            again(JOBS_S, lambda: asyncio.to_thread(watch.jobs)),
            again(TRAININGS_S, lambda: asyncio.to_thread(watch.trainings)),
            again(WAKES_S, wake),
        )
    finally:  # an E-STOP and then the end of the agent: the next one must not go on
        halt()
