"""The trained models of this computer and how one is given to the arm. A person does it on the Run
page, an AI app with a tool."""

from __future__ import annotations

from typing import TYPE_CHECKING

from armlab import policymodels, training
from armlab.jobs.manager import Refused

if TYPE_CHECKING:
    from armlab.agent.runtime import AgentRuntime
    from armlab.jobs.manager import JobManager


def trained() -> dict[str, dict]:
    """The finished trainings whose model was seen whole on Hugging Face, newest first."""
    return {
        run["id"]: run
        for run in training.RunStore().list()
        if run["output_state"] == "verified" and run["output_revision"]
    }


def here(run: dict) -> dict | None:
    found = policymodels.read(run["id"])
    return found if found and found["revision"] == run["output_revision"] else None


def load(runtime: AgentRuntime, jobs: JobManager, run_id: str) -> None:
    """KeyError: there is no such model. ``Refused``: why it cannot be loaded."""
    jobs.ensure_ready()  # loading takes the processor that a recording needs
    with runtime.operation() as worker:
        if run_id == policymodels.PRACTICE and policymodels.has_practice(worker.device):
            model = policymodels.practice(runtime.faults)
        else:
            run = trained()[run_id]
            found = here(run)
            if found is None:
                raise Refused("Download this model first.")
            if problems := policymodels.device_problems(found, worker.device):
                raise Refused(problems[0])
            model = policymodels.runnable(run_id, run["dataset"], found)
        try:
            worker.set_model(model)
        except BaseException:
            model.client.close()  # nobody else knows its process
            raise
