"""A job that only waits: exercises the job machinery in tests."""

from __future__ import annotations

import time


def run(params: dict, ctx) -> dict:
    steps = int(params.get("steps", 3))
    for step in range(steps):
        ctx.progress(step / steps, f"step {step + 1}/{steps}")
        ctx.log(f"step {step + 1}")
        time.sleep(float(params.get("step_s", 0.1)))
    if params.get("fail"):
        raise RuntimeError(str(params["fail"]))
    return {"steps": steps}
