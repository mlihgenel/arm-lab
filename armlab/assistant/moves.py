"""Tools that move the simulated arm.

Nothing here decides whether the arm may move: each step carries who asks and how many stops it
knew of, and the control thread refuses it when no person allows it (see ``armlab/assisted.py``)."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import math
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

import anyio
import anyio.to_thread
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from armlab import assisted, modelload, oscompat, policymodels
from armlab.assistant.registry import Answer, NoArgs, Tool, ToolError, caller
from armlab.assistant.scenes import Draft, _valid
from armlab.hw.base import JOINTS
from armlab.jobs.manager import Refused
from armlab.protocol import Ack, Command, State, StatusSnapshot
from armlab.protocol import CommandType as C
from armlab.replay import Planned
from armlab.sim import gripperview, scenefile
from armlab.sim import scene as simscene
from armlab.sim.scenestore import SceneNotFound, SceneStore
from armlab.web.mergecheck import OneCheck

if TYPE_CHECKING:
    from armlab.agent.runtime import AgentRuntime
    from armlab.jobs.manager import JobManager

LINK = "/#/operate"
THREADS = 4  # of their own, as in registry.py: the panel keeps all of its threads
ACCEPT_S = 5.0  # for the control thread to take a command
RESET_S = 5.0
LOAD_S = 40.0  # a model, until it answers
HOME_S = 30.0
MORE_S = 15.0  # than a movement should take
LONGEST_EPISODE_S = 90.0
LONGEST_RUN_S = 60.0
LOOK_EVERY_S = 2.8  # what the Run page begins with
LOOK_S = 0.1
STILL_S = 1.5  # until an object that was let go lies still

NOT_SIM = "This lab uses a real arm or the demo now, or the simulated arm is not connected. " + (
    "An AI app can only move the simulated arm. A person selects it on Operate; "
    "use sim_connect to connect it."
)
NO_REST = "This arm has no rest pose yet. A person saves one on the Operate page."
NOT_KNOWN = "Something else changed the arm or the table right after. Look at sim_scene_now."
ONE = "Another movement was asked for and is not finished. Wait for its answer first."
SLOW = "The arm did not finish in time, so it was stopped. Look at arm_status."
IN_THE_WAY = (
    "The arm did not get to where this model starts: something on the table may be in its way. "
    "sim_reset puts the objects in new places. Then run the model again."
)
ARRIVED_S = 1.0  # until the status shows it
SILENT = "The control loop does not answer. A person has to look at the arm."
CHANGED = assisted.CHANGED
ASK = "Tell the person how it ended, and ask before you move the arm again."


class PlanCheck(OneCheck):
    COMMAND = tuple(oscompat.module_command("armlab.sim.pickplace"))
    ANSWER = "plan"
    TIMEOUT_S = 45
    FAILED = "No movement could be worked out. The agent log has the details."
    SLOW = "Working out a movement takes too long on this computer."


class PickPlace(BaseModel):
    model_config = ConfigDict(extra="forbid")
    object: str | None = Field(None, description="Its id. Left out: the object of the task.")
    into: str | None = Field(None, description="Id of a container. Left out: that of the task.")


class Replay(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: str
    episode: int = Field(ge=1, description="Counted from 1, as in the panel.")


class UseScene(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scene: str


class RunModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(description="Id of its training.")
    scene: Literal["now", "own"] = "now"
    seconds: float = Field(20, ge=1, le=LONGEST_RUN_S, allow_inf_nan=False)


class End(NamedTuple):
    how: Literal["done", "stop", "estop", "problem"]
    why: str | None
    snap: StatusSnapshot


class Try:
    """One call of a tool: every step of it knows of the same stops and the same arm."""

    def __init__(self, runtime: AgentRuntime, *, environment: bool = False) -> None:
        self._commands = runtime.person_commands
        self._person_stops = runtime.person_stops
        self._interruptions = runtime.interruptions
        self._gone = threading.Event()
        snap = runtime.snapshot()
        if (
            not snap.sim
            or snap.mode != "run"
            or (snap.state is State.DISCONNECTED and not environment)
        ):
            raise ToolError(NOT_SIM)
        if not snap.assistant.allowed or not snap.clients:
            raise ToolError(assisted.NOT_ALLOWED)
        if snap.worker_stale:
            raise ToolError(SILENT)
        if snap.transitioning or (snap.switch and snap.switch.step not in ("done", "failed")):
            raise ToolError(assisted.BUSY)
        if snap.state is not State.IDLE and not (environment and snap.state is State.DISCONNECTED):
            raise ToolError(assisted.BUSY)
        if environment and (runtime.commands_running() or snap.policy.state == "loading"):
            raise ToolError(assisted.BUSY)
        self._runtime, self._stops, self._arm = runtime, snap.stops, snap.generation
        self._grant = snap.assistant.grant

    async def until(
        self, ready: Callable[[StatusSnapshot], bool], seconds: float, late: str
    ) -> StatusSnapshot:
        end = time.monotonic() + seconds
        while True:
            snap = self._runtime.snapshot()
            if snap.generation != self._arm or snap.mode != "run":
                raise ToolError(CHANGED)
            if snap.worker_stale:
                raise ToolError(SILENT)
            if ready(snap):
                return snap
            if time.monotonic() > end:
                raise ToolError(late)
            await asyncio.sleep(LOOK_S)

    def known(self, call: str) -> dict[str, Any]:
        return {
            "assistant": {"name": caller.get(), "call": call},
            "stops": self._stops,
            "grant": self._grant,
            "person_commands": self._commands,
            "generation": self._arm,
            "person_stops": self._person_stops,
            "interruptions": self._interruptions,
        }

    def check(self) -> None:
        if self._gone.is_set():
            raise ToolError(assisted.GONE)
        snap = self._runtime.snapshot()
        if snap.generation != self._arm or snap.mode != "run" or not snap.sim:
            raise ToolError(CHANGED)
        if (
            snap.stops != self._stops
            or self._runtime.person_stops != self._person_stops
            or self._runtime.interruptions != self._interruptions
        ):
            raise ToolError(assisted.STOPPED)
        if not snap.assistant.allowed or not snap.clients:
            raise ToolError(assisted.NOT_ALLOWED)
        if snap.assistant.grant != self._grant:
            raise ToolError(assisted.OTHER_GRANT)
        if self._runtime.person_commands != self._commands:
            raise ToolError(CHANGED)

    async def ask(self, cmd: C, call: str, /, **args: Any) -> None:
        self.check()
        known = self.known(call)
        command = Command(type=cmd, args={**args, **known})
        future = asyncio.wrap_future(self._runtime.submit(command))
        try:
            reply = await asyncio.wait_for(future, ACCEPT_S)
        except TimeoutError:
            raise ToolError(SILENT) from None
        if not isinstance(reply, Ack):
            raise ToolError(reply.message)

    async def move(self, cmd: C, within: float, /, **args: Any) -> End:
        """Until the arm is still again. When nobody waits any more, it stops."""
        call, ended = uuid.uuid4().hex, False
        try:
            await self.ask(cmd, call, **args)
            snap = await self.until(
                lambda s: s.assistant.call == call and s.assistant.ended is not None, within, SLOW
            )
            ended = True
        finally:
            if not ended:
                self._runtime.assistant_gone(call)
        assert snap.assistant.ended is not None
        return End(snap.assistant.ended, snap.assistant.message, snap)


def _told(end: End) -> dict[str, Any]:
    if end.how == "done":
        return {"ended": "done"}
    why = {
        "stop": "The arm was stopped.",
        "estop": "The emergency stop was pressed. Only a person can unlock the arm.",
    }.get(end.how, "The arm stopped by itself.")
    return {"ended": end.how, "why": end.why or why, "next": ASK}


def _file(now: dict[str, Any]) -> scenefile.SceneFile:
    return now["file"] or SceneStore().get(now["scene"])


def _inside(container: scenefile.Container, x: float, y: float, z: float) -> bool:
    turn = math.radians(-container.turn)
    dx, dy = x - container.at[0], y - container.at[1]
    along = dx * math.cos(turn) - dy * math.sin(turn)
    across = dx * math.sin(turn) + dy * math.cos(turn)
    if z < 0 or z > container.height + 0.05:  # held high above it is not in it
        return False
    if container.shape == "cup":
        return math.hypot(along, across) < container.inner[0] / 2
    return abs(along) < container.inner[0] / 2 and abs(across) < container.inner[1] / 2


def _things(now: dict[str, Any], file: scenefile.SceneFile) -> list[dict[str, Any]]:
    rows = []
    for part in file.objects:
        if part.fixed:
            [x, y] = (float(v) for v in (part.start.x, part.start.y))
            rows.append({"id": part.id, "shape": part.shape, "fixed": True, "at": [x, y]})
            continue
        x, y, z = now["objects"][name(now, part.id)][:3]
        inside = next((c.id for c in file.containers if _inside(c, x, y, z)), None)
        place = {"at": [round(x, 3), round(y, 3)], "height_m": round(z, 3), "in": inside}
        rows.append({"id": part.id, "shape": part.shape, "fixed": False, **place})
    return rows


def name(now: dict[str, Any], part: str) -> str:
    """What the simulation calls this object: only those of a person's scene have a prefix."""
    from armlab.sim import scenebuild

    return part if now["file"] is None else scenebuild.item(part)


class Moves:
    def __init__(
        self, runtime: AgentRuntime, jobs: JobManager | None, planner: Any, checker: Any = None
    ) -> None:
        self._runtime, self._jobs, self._planner = runtime, jobs, planner
        self._checker = checker
        self._one = False  # used in the event loop only
        self._threads = anyio.CapacityLimiter(THREADS)

    @contextlib.asynccontextmanager
    async def _begin(self, *, environment: bool = False) -> AsyncIterator[Try]:
        if self._one:
            raise ToolError(ONE)
        self._one = True
        try:
            moving = Try(self._runtime, environment=environment)
            try:
                yield moving
            finally:
                moving._gone.set()
        finally:
            self._one = False

    async def _off(self, call: Callable, *args: Any) -> Any:
        """Slow work off the event loop. Whoever goes away does not wait for it."""
        try:
            return await anyio.to_thread.run_sync(
                call, *args, abandon_on_cancel=True, limiter=self._threads
            )
        except ImportError as exc:
            raise ToolError(f"This arm-lab cannot do it: {exc} is not installed.") from None
        except KeyError:
            raise ToolError("There is no such model in this lab.") from None
        except (Refused, ValueError, RuntimeError, OSError) as exc:
            raise ToolError(str(exc)) from None

    def _table(self) -> dict[str, Any]:
        with self._runtime.operation() as worker:
            now = worker.scene_now() if hasattr(worker, "scene_now") else None
        if now is None:
            raise ToolError(NOT_SIM)
        return now

    async def _after(
        self, moving: Try, ready: Callable
    ) -> tuple[StatusSnapshot, dict[str, Any]] | None:
        """The status and the table after what was let go had a moment to lie still. None:
        something else happened meanwhile, so they do not say how the movement went."""
        end = time.monotonic() + STILL_S

        def over(snap: StatusSnapshot) -> bool:
            return snap.state is not State.IDLE or ready(snap) or time.monotonic() > end

        with contextlib.suppress(ToolError):
            snap = await moving.until(over, STILL_S + ACCEPT_S, "")
            now = await self._off(self._table)
            if snap.state is State.IDLE and now["resets"] == now["resets_then"]:
                return snap, now
        return None

    async def _in_place(self, moving: Try) -> dict[str, Any]:
        after = await self._after(moving, lambda s: s.sim_success is True)
        if after is None:
            return {"object_in_place": None, "next": NOT_KNOWN}
        return {"object_in_place": after[0].sim_success}

    # -------------------------------------------------------- the tools

    async def scene_now(self, args: NoArgs) -> Answer:
        now = await self._off(self._table)
        file = await self._off(_file, now)
        snap = self._runtime.snapshot()
        found = {
            "scene": now["scene"],
            "content": {
                **scenefile.content(file),
                **({"look": "studio"} if now["file"] is None else {}),
            },
            "trying": snap.sim_scene_trying,
            "state": snap.state.value,
            "ai_apps_may_move": snap.assistant.allowed,
            "objects": _things(now, file),
            "containers": [
                {"id": c.id, "shape": c.shape, "at": list(c.at), "inner": list(c.inner)}
                for c in file.containers
            ],
            "task": {"put": file.task.put, "in": file.task.into, "text": file.task.text},
            "object_in_place": snap.sim_success,
        }
        return Answer(found, LINK)

    async def _switch(
        self,
        moving: Try,
        scene: str | None,
        *,
        draft: scenefile.SceneFile | None = None,
        undo: str | None = None,
    ) -> dict[str, Any]:
        moving.check()
        snap = self._runtime.snapshot()
        if (
            draft is not None
            and snap.state is State.IDLE
            and snap.sim_scene_revision == scenefile.revision(draft)
        ):
            return {"already": True, "scene": snap.sim_scene}
        if (
            draft is None
            and undo is None
            and snap.state is State.IDLE
            and (scene is None or (snap.sim_scene == scene and not snap.sim_scene_trying))
        ):
            if scene is None or scene in simscene.SCENES:
                return {"already": True, "scene": snap.sim_scene}

            def revision() -> str:
                try:
                    return scenefile.revision(SceneStore().get(scene))
                except (SceneNotFound, ValueError) as exc:
                    raise ToolError(f"This scene cannot be used. {exc}") from None

            saved = await self._off(revision)
            moving.check()
            if saved == snap.sim_scene_revision:
                return {"already": True, "scene": scene}
        call = uuid.uuid4().hex
        ended = False
        try:
            switch = await self._off(
                functools.partial(
                    self._runtime.switch_target,
                    "sim",
                    None,
                    scene,
                    assistant=moving.known(call),
                    gone=moving._gone,
                    draft=draft,
                    undo=undo,
                )
            )
            snap = await moving.until(
                lambda s: (
                    s.switch is None or s.switch.id != switch or s.switch.step in ("done", "failed")
                ),
                75,
                SLOW,
            )
            ended = True
            if snap.switch is None or snap.switch.id != switch:
                raise ToolError(CHANGED)
            if snap.switch.step != "done":
                raise ToolError(snap.switch.message or SLOW)
            moving.check()
            return {"already": False, "scene": snap.sim_scene, "undo": snap.sim_scene_undo}
        finally:
            if not ended:
                moving._gone.set()
                self._runtime.assistant_gone(call)

    async def connect(self, args: NoArgs) -> Answer:
        async with self._begin(environment=True) as moving:
            return Answer(await self._switch(moving, None), LINK)

    async def use_scene(self, args: UseScene) -> Answer:
        async with self._begin(environment=True) as moving:
            return Answer(await self._switch(moving, args.scene), LINK)

    async def try_scene(self, args: Draft) -> Answer:
        async with self._begin(environment=True) as moving:
            draft = _valid(args.scene)
            snap = self._runtime.snapshot()
            if snap.state is State.IDLE and snap.sim_scene_revision == scenefile.revision(draft):
                return Answer({"already": True, "scene": snap.sim_scene}, LINK)
            if self._checker is None:
                raise ToolError("This arm-lab cannot check scenes.")
            checking = asyncio.create_task(
                self._off(
                    self._checker.run, {"scene": scenefile.content(draft)}, moving._gone.is_set
                )
            )
            try:
                while not checking.done():
                    await asyncio.wait({checking}, timeout=LOOK_S)
                    moving.check()
                report = await checking
            finally:
                if not checking.done():
                    moving._gone.set()
                    self._checker.close()
                    checking.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await checking
            moving.check()
            if not report["ok"]:
                problem = next(
                    (p.get("message", "") for p in report["problems"] if p.get("blocking")), ""
                )
                raise ToolError(
                    f"The scene did not pass its check. {problem} "
                    "Correct it with scene_check first."
                )
            await self._off(SceneStore().keep_check, scenefile.revision(draft), report)
            result = await self._switch(moving, snap.sim_scene, draft=draft)
            shown = gripperview.shown(report, snap.sim_gripper_turn or 0)["problems"]
            warnings = [p.get("message", "")[:200] for p in shown[:3]]
            return Answer({**result, "trying": True, "warnings": warnings}, LINK)

    async def put_back(self, args: NoArgs) -> Answer:
        async with self._begin(environment=True) as moving:
            snap = self._runtime.snapshot()
            if snap.sim_scene_undo is None:
                raise ToolError("There is no scene change to put back.")
            return Answer(
                await self._switch(moving, snap.sim_scene_previous, undo=snap.sim_scene_undo), LINK
            )

    async def reset(self, args: NoArgs) -> Answer:
        async with self._begin() as moving:
            before = (await self._off(self._table))["resets"]
            await moving.ask(C.SIM_RESET, uuid.uuid4().hex)

            def placed(snap: StatusSnapshot) -> bool:
                with self._runtime.operation() as worker:
                    now = worker.scene_now()
                return now is not None and now["resets"] > before

            await moving.until(placed, RESET_S, "The objects could not be placed. Try sim_home.")
            now = await self._off(self._table)
            file = await self._off(_file, now)
            return Answer({"objects": _things(now, file)}, LINK, note="new places")

    async def home(self, args: NoArgs) -> Answer:
        async with self._begin() as moving:
            if not self._runtime.snapshot().rest.valid:
                raise ToolError(NO_REST)
            end = await moving.move(C.REST_GO, HOME_S)
            return Answer(_told(end), LINK, note=end.how)

    async def pick_place(self, args: PickPlace) -> Answer:
        async with self._begin() as moving:
            now = await self._off(self._table)
            file = await self._off(_file, now)
            put, into = args.object or file.task.put, args.into or file.task.into
            free = [part.id for part in file.objects if not part.fixed]
            boxes = [container.id for container in file.containers]
            if put not in free:
                raise ToolError(f"There is no such object to take. There is: {', '.join(free)}.")
            if into not in boxes:
                raise ToolError(f"There is no such container. There is: {', '.join(boxes)}.")
            objects = {part: now["objects"][name(now, part)] for part in free}
            rest = {**now["limits"], "gripper_turn": now["gripper_turn"]}
            content = scenefile.content(file)
            content["look"] = "studio"  # how it looks does not matter, and "classic" is not free
            request = {
                "scene": content,
                "put": put,
                "into": into,
                "now": {"joints": now["joints"], "objects": objects, **rest},
            }
            gone = threading.Event()
            try:
                found = await self._off(self._planner.run, request, gone.is_set)
            except asyncio.CancelledError:
                gone.set()
                self._planner.close()
                raise
            plan = Planned(
                goals=np.array(found["goals"], dtype=float).reshape(-1, len(JOINTS)),
                objects=now["objects"],
                scene_id=now["scene_id"],
                resets=now["resets"],
                gripper_turn=now["gripper_turn"],
                fps=float(found["fps"]),
            )
            end = await moving.move(C.SIM_PLAY, plan.seconds + MORE_S, plan=plan)
            result = {"object": put, "into": into, **_told(end)}
            if end.how == "done":
                if (put, into) == (file.task.put, file.task.into):
                    result.update(await self._in_place(moving))
                elif (after := await self._after(moving, lambda _: False)) is None:
                    result.update(object_in_place=None, next=NOT_KNOWN)
                else:
                    rows = _things(after[1], file)
                    inside = next(row["in"] for row in rows if row["id"] == put)
                    result["object_in_place"] = inside == into
                if result["object_in_place"] is not True:
                    result.setdefault("next", "It did not end up there. Look at sim_scene_now.")
            return Answer(result, LINK, note=f"{put} into {into}: {end.how}")

    async def replay(self, args: Replay) -> Answer:
        async with self._begin() as moving:

            def load() -> None:
                rows = [r for r in self._runtime.datasets() if r["name"] == args.dataset]
                if len(rows) != 1:
                    raise ToolError("There is no such dataset. Ask dataset_list for the names.")
                with self._runtime.operation() as worker:
                    worker.load_replay(args.dataset, rows[0]["dataset_id"], args.episode - 1)

            await self._off(load)
            seen = self._runtime.snapshot().seq
            wanted = (args.dataset, args.episode - 1)
            snap = await moving.until(
                lambda s: s.seq > seen + 1 and (s.replay.dataset, s.replay.episode) == wanted,
                ACCEPT_S,
                CHANGED,
            )
            episode, seconds = snap.replay.id, snap.replay.seconds or 0.0
            if seconds > LONGEST_EPISODE_S:
                raise ToolError(
                    f"This episode is longer than {LONGEST_EPISODE_S:g} seconds. "
                    "A person can play it in the panel."
                )
            about = {"dataset": args.dataset, "episode": args.episode}
            notes = {"not_as_recorded": list(snap.replay.notes)} if snap.replay.notes else {}
            if not snap.replay.at_start:
                end = await moving.move(C.REPLAY_HOME, HOME_S, replay=episode)
                if end.how != "done":
                    return Answer({**about, **_told(end)}, LINK, note=end.how)
            end = await moving.move(C.REPLAY_START, seconds + MORE_S, replay=episode)
            result = {**about, **notes, **_told(end), "seconds": round(seconds, 1)}
            if end.how == "done":
                result.update(await self._in_place(moving))
            return Answer(result, LINK, note=f"{args.dataset}, {args.episode}: {end.how}")

    async def _turn_for(self, moving: Try, model: str) -> dict[str, Any]:
        """The camera sits on the gripper: turned otherwise than in the training, the model sees
        everything turned and misses."""

        def learned() -> int | None:
            run = modelload.trained().get(model)
            return None if run is None else modelload.gripper_turn(run, self._runtime.datasets())

        wanted = await self._off(learned)
        before = self._runtime.snapshot().sim_gripper_turn
        if wanted is None or before is None or wanted == before:
            return {}
        await moving.ask(C.SIM_GRIPPER, uuid.uuid4().hex, turn=wanted)
        await moving.until(lambda s: s.sim_gripper_turn == wanted, ACCEPT_S, SILENT)
        return {"gripper_turned": {"from": before, "to": wanted}}

    async def run_model(self, args: RunModel) -> Answer:
        async with self._begin(environment=args.scene == "own") as moving:
            jobs = self._jobs
            if jobs is None:
                raise ToolError("This arm-lab cannot run models.")
            if args.scene == "own":

                def own_scene() -> modelload.Learned:
                    if args.model == policymodels.PRACTICE:
                        return modelload.Learned()
                    run = modelload.trained()[args.model]
                    found = modelload.here(run)
                    if found is None:
                        raise ToolError("Download this model first.")
                    with self._runtime.operation() as worker:
                        if problems := policymodels.device_problems(found, worker.device):
                            raise ToolError(problems[0])
                    return modelload.training_scene(run, self._runtime.datasets())

                learned = await self._off(own_scene)
                if learned.scene is None:
                    raise ToolError(
                        "The model's training scene is unknown. Ask which scene to use."
                    )
                await self._switch(moving, learned.scene)
            snap = self._runtime.snapshot()
            if snap.policy.model != args.model or snap.policy.state != "ready":
                moving.check()
                await self._off(modelload.load, self._runtime, jobs, args.model, moving.check)
                moving.check()
                seen = self._runtime.snapshot().seq
                snap = await moving.until(
                    lambda s: s.seq > seen + 1 and s.policy.state != "loading",
                    LOAD_S,
                    "The model takes too long to load.",
                )
            if snap.policy.model != args.model:
                raise ToolError(CHANGED)
            if snap.policy.state != "ready":
                raise ToolError(f"The model could not be loaded: {snap.policy.message}")
            turned = await self._turn_for(moving, args.model)
            if not snap.policy.at_start:
                end = await moving.move(C.POLICY_HOME, HOME_S, model=args.model)
                if end.how != "done":
                    return Answer({"model": args.model, **_told(end)}, "/#/run", note=end.how)
                await moving.until(lambda s: s.policy.at_start, ARRIVED_S, IN_THE_WAY)
            end = await moving.move(
                C.POLICY_START,
                args.seconds + MORE_S,
                model=args.model,
                seconds=args.seconds,
                look_every_s=LOOK_EVERY_S,
            )
            ran = end.snap.policy
            result = {
                "model": args.model,
                **_told(end),
                "seconds": None if ran.attempt_s is None else round(ran.attempt_s, 1),
                "seed": ran.attempt_seed,
                "object_in_place": None,
            }
            if args.scene == "own":
                result.update(
                    scene=learned.scene, scene_changed=learned.changed, what_changed=learned.what
                )
            result.update(turned)
            if end.how == "done":
                result.update(await self._in_place(moving))
            return Answer(result, "/#/run", note=f"model {args.model}: {end.how}")


def tools(
    runtime: AgentRuntime, jobs: JobManager | None, planner: Any, checker: Any = None
) -> list[Tool]:
    """``planner``: a ``PlanCheck`` of its own, or what answers in its place."""
    moves = Moves(runtime, jobs, planner, checker)

    def moving(tool: str, about: str, args: type[BaseModel], run: Any, **effects: bool) -> Tool:
        return Tool(tool, about, args, "act", run, read_only=False, moves=True, **effects)

    return [
        Tool(
            "sim_scene_now",
            "What is on the table of the simulated arm now: each object and where it is (metres "
            "from the base of the arm: x forward, y to the left), the container it is in, the "
            "containers, the task, and whether a person lets AI apps move this arm.",
            NoArgs,
            "look",
            moves.scene_now,
        ),
        moving(
            "sim_connect",
            "Connect the selected simulated arm.",
            NoArgs,
            moves.connect,
            idempotent=True,
            connects=True,
        ),
        moving(
            "sim_use_scene",
            "Choose a scene and reconnect the simulated arm.",
            UseScene,
            moves.use_scene,
            idempotent=True,
            connects=True,
        ),
        moving(
            "sim_try_scene",
            "Check a scene and put a temporary copy on the simulated table. Use sim_scene_now "
            "for the current content. Keep it with scene_save and keep=true, or put it back.",
            Draft,
            moves.try_scene,
            connects=True,
        ),
        moving(
            "sim_put_back",
            "Restore the scene before the assistant changed it.",
            NoArgs,
            moves.put_back,
            connects=True,
        ),
        moving(
            "sim_reset",
            "Put the simulated objects in new places, as at the start of an episode. The arm "
            "does not move. How they lie now is lost.",
            NoArgs,
            moves.reset,
            destructive=True,
        ),
        moving(
            "sim_home",
            "Move the simulated arm to its rest pose.",
            NoArgs,
            moves.home,
            idempotent=True,
        ),
        moving(
            "sim_pick_place",
            "Let the simulated arm take an object and put it in a container. The movement is "
            "worked out and tried in the physics first; when none works, it says why and the arm "
            "stays still. This is no trained model. Answers when the arm is still again, after "
            "10 to 40 seconds. ended: done only says that the movement is over; object_in_place "
            "says whether it worked.",
            PickPlace,
            moves.pick_place,
        ),
        moving(
            "sim_replay",
            "Play a recorded episode on the simulated arm, also one of a real arm. In another "
            "scene only the arm moves. At most 90 seconds long. Answers when it is over.",
            Replay,
            moves.replay,
        ),
        moving(
            "sim_run_model",
            "Let a trained model move the simulated arm, at most 60 seconds, and say whether the "
            "object is in its place at the end. The model has to be downloaded already. One run "
            "says little: this is no evaluation. Use scene=own to select its known training scene "
            "and connect before running. A null scene_changed means the scene identities "
            "could not be compared; what_changed says whether the table changed or only the "
            "physics. The gripper is first turned as in the training when that is known; "
            "gripper_turned says so: tell the person.",
            RunModel,
            moves.run_model,
            connects=True,
        ),
    ]
