"""Why the runtime refuses something; the panel shows the reason."""

from __future__ import annotations

from typing import Literal

SwitchCode = Literal["needs_choice", "needs_rest", "busy", "locked", "scene", "unavailable"]


class RuntimeConflict(RuntimeError):
    """An incompatible operation or mode; the panel should show the reason."""


class OperationRunning(RuntimeConflict):
    """A short request is still being answered: trying again in a moment helps."""


class SwitchRefused(RuntimeConflict):
    """The arm cannot be switched now. ``code`` tells the panel what to ask or show."""

    def __init__(self, code: SwitchCode, message: str) -> None:
        super().__init__(message)
        self.code = code
