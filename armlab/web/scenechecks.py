"""Whether a scene can be used, worked out in a process of its own: the control loop and the
event loop do not wait for the simulation."""

from __future__ import annotations

from armlab import oscompat
from armlab.web.mergecheck import OneCheck


class SceneCheck(OneCheck):
    COMMAND = tuple(oscompat.module_command("armlab.sim.scenecheck"))
    ANSWER = "report"
    TIMEOUT_S = 120
    FAILED = "This scene could not be checked. Check the agent log."
    SLOW = "Checking this scene takes too long."
