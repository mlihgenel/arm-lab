"""What an experiment waits for: a job, a card or a training on Hugging Face. It is looked at here,
so that no model is asked while nothing happens, and the panel does not have to be open."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from armlab import training
from armlab.assistant.chats import Chats
from armlab.assistant.experiments import Experiment, Experiments, Step
from armlab.jobs import ACTIVE, Store

log = logging.getLogger(__name__)

BEGINS_S = 60.0  # for a job to be there after its step was noted
DOWNLOADS = 3  # of one model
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
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._lab, self._jobs, self._chats, self._clock = experiments, jobs, chats, clock
        self._refresh, self._model_here = refresh, model_here
        self._download, self._scores = download, scores

    def jobs(self) -> None:
        for one, step in self._open():
            if step.state == "asked":
                self._card(one, step)
            elif step.kind != "training":
                self._job(one, step)

    def trainings(self) -> None:
        for one, step in self._open():
            if step.kind == "training" and step.state == "running" and step.training is not None:
                self._training(one, step, step.training)

    # ------------------------------------------------------------------ inside

    def _open(self) -> list[tuple[Experiment, Step]]:
        """Also of a paused experiment, and of one that is over: a job may end after that."""
        rows, _ = self._lab.all()
        return [(one, step) for one in rows for step in one.steps if step.ended_at is None]

    def _card(self, one: Experiment, step: Step) -> None:
        try:
            card = self._chats.read(step.chat or "").cards[step.card or ""]
        except KeyError:  # its chat was deleted: nobody can press it any more
            self._lab.finish(one.id, step.n, "declined")
            return
        if card["outcome"] == "started" and card["job"]:
            kind = "training" if step.kind == "training" else "job"
            self._lab.began(one.id, step.n, **{kind: card["job"]})
        elif card["outcome"] in ("declined", "changed"):
            self._lab.finish(one.id, step.n, "declined")

    def _job(self, one: Experiment, step: Step) -> None:
        if step.job is None:
            found = next((job for job in self._jobs.list() if _belongs(job, one, step)), None)
            if found is None:
                if self._clock() - step.began_at > BEGINS_S:
                    self._lab.finish(one.id, step.n, "failed", made=0, result={"job": None})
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
            self._lab.finish(one.id, step.n, "failed", result={"training": None, "model": None})
            return
        except (OSError, RuntimeError) as exc:
            log.warning("a training could not be looked at: %s", type(exc).__name__)
            return
        if run["state"] not in training.FINISHED or run["output_state"] == "pending":
            return
        result = {"training": run["state"], "model": name}
        if run["output_state"] == "verified":
            if self._model_here(run):
                self._lab.finish(one.id, step.n, "done", result=result)
                return
            jobs = [job for job in self._jobs.list() if _brings(job, name)]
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
