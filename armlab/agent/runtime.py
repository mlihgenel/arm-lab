"""Own the active worker and the handoff between setup and run."""

from __future__ import annotations

import contextlib
import functools
import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import TYPE_CHECKING

from armlab import assisted, calibfiles, config, paths, settings
from armlab.agent.conflict import OperationRunning, RuntimeConflict
from armlab.agent.switch import TargetSwitch
from armlab.config import SIM_INSTALL, SafetyConfig, selected_device
from armlab.jobs.manager import JobManager
from armlab.protocol import Ack, Command, ErrorCode, ErrorMsg, State, StatusSnapshot
from armlab.setupmode import MockBench, SetupWorker, Wizard, WizardError

if TYPE_CHECKING:
    from armlab.web.app import WorkerLike
    from armlab.worker import Worker

log = logging.getLogger(__name__)
TRANSITION_SHUTDOWN_TIMEOUT_S = 5.0


EDITED = "The device file was edited meanwhile and was left as it is."


class AgentRuntime:
    """One stable API dependency, with at most one owner of the hardware.

    The lock protects admission and publication. Slow setup, worker shutdown and construction
    happen outside it, so status and safety requests can still reach the runtime.
    """

    def __init__(
        self,
        worker: WorkerLike | None = None,
        *,
        wizard: Wizard | None = None,
        entry: paths.DeviceEntry | None = None,
        safety: SafetyConfig | None = None,
        faults: frozenset[str] = frozenset(),
        build: Callable[[paths.DeviceEntry], Worker] | None = None,
        sim: bool = False,
        on_mode_change: Callable[[paths.DeviceEntry | None, str, int], None] | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._settings_lock = threading.Lock()
        self._worker = worker if worker is not None else SetupWorker(wizard)
        self._wizard = wizard
        self.entry = entry
        self.sim = sim or bool(getattr(getattr(worker, "device", None), "is_sim", False))
        self._inherent_sim = self._is_inherent_sim(entry)
        self.safety = safety
        self.faults = faults
        self._build = build
        self._on_mode_change = on_mode_change
        self._managed = safety is not None or build is not None
        self.jobs = (
            JobManager(
                recording=self.recording_dataset,
                model_running=self.model_running,
                write_root=self._import_root,
            )
            if self._managed
            else None
        )
        self._clients = 0
        self._client_gone_pending = False
        self._operations = 0
        self._root_changing = False
        self._commands: set[Future] = set()
        self._transitioning = False
        self._transition_done = threading.Event()
        self._transition_done.set()
        self._closing = False
        self._blocked = False
        self._stranded: Worker | None = None
        self._estop_pending = False
        self._generation = 0
        self._person_stops = self._person_estops = 0
        self._datasets_generation = 0
        self._device_revision = self._current_device_revision(entry)
        self._saved: tuple[dict, dict] | None = None
        self._setup_profile: dict | None = None  # of the device that is set up again
        self._mock_bench = False  # a first setup finds made-up arms and cameras (tests)
        self._switch = TargetSwitch(self)

    def _import_root(self):
        device = getattr(self._worker, "device", None)
        return device.datasets.write_root if device is not None else None

    @classmethod
    def running(
        cls,
        entry: paths.DeviceEntry,
        safety: SafetyConfig,
        faults: frozenset[str] = frozenset(),
        *,
        on_mode_change: Callable[[paths.DeviceEntry | None, str, int], None] | None = None,
        sim: bool = False,
        mock_bench: bool = False,
    ) -> AgentRuntime:
        sim = selected_device(entry.path, sim=sim).is_sim
        runtime = cls(
            entry=entry, safety=safety, faults=faults, on_mode_change=on_mode_change, sim=sim
        )
        runtime._mock_bench = mock_bench
        runtime._worker = runtime._build_worker(entry)
        return runtime

    def _build_worker(self, entry: paths.DeviceEntry) -> Worker:
        if self._build is not None:
            return self._build(entry)
        from armlab.hw.factory import backend_versions, build_backends, build_dataset_factory
        from armlab.worker import Worker

        assert self.safety is not None and self.jobs is not None
        device = selected_device(entry.path, sim=self.sim)
        if device.is_sim != self.sim:
            raise RuntimeConflict("The device simulation mode changed. Restart the agent.")
        follower, leader, camera = build_backends(device, self.faults)
        # Backend construction is lazy: only Connect opens arms and cameras.
        return Worker(
            device,
            self.safety,
            follower,
            leader,
            camera,
            versions=backend_versions(device),
            rest_path=paths.rest_pose_file(entry, sim=self.sim),
            sim_settings_path=paths.sim_settings_file(entry) if self.sim else None,
            dataset_factory=build_dataset_factory(device, follower, self.faults),
            dataset_busy=self.jobs.dataset_busy,
            dataset_guard=self.jobs.exclusive,
        )

    def start(self) -> None:
        if self._managed and self._wizard is None:
            self._worker.start()
            self.jobs.start()

    @staticmethod
    def _current_device_revision(entry: paths.DeviceEntry | None) -> str | None:
        if entry is None or settings.refusal(entry) is not None:
            return None
        return settings.revision(entry.path)

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    @property
    def datasets_generation(self) -> int:
        with self._lock:
            return self._datasets_generation

    def device_spec(self) -> str | None:
        with self._lock:
            return str(self.entry.path) if self.entry is not None else None

    def mode_info(self) -> dict:
        with self._lock:
            return self._mode_info_locked()

    def _mode_info_locked(self) -> dict:
        setup = self._wizard is not None
        return {
            "mode": "setup" if setup else "run",
            "sim": self.sim,
            "setup": setup,
            "transitioning": self._transitioning,
            "generation": self._generation,
        }

    def snapshot(self) -> StatusSnapshot:
        with self._lock:
            snap = self._worker.snapshot()
            updates = {
                "mode": "setup" if self._wizard is not None else "run",
                "sim": self.sim,
                "transitioning": self._transitioning,
                "generation": self._generation,
                "clients": self._clients,
                "switch": self._switch.status(),
            }
            if self._blocked:
                updates.update(
                    worker_stale=True, message="Hardware release not confirmed. Restart the agent."
                )
            elif self._transitioning and snap.worker_stale:
                updates.update(
                    worker_stale=False, failure_hint=None, message="Changing agent mode."
                )
            if self._estop_pending and self._wizard is not None:
                updates["state"] = State.ESTOP
            return snap.model_copy(update=updates)

    @staticmethod
    def _is_inherent_sim(entry: paths.DeviceEntry | None) -> bool:
        if entry is None:
            return False
        try:
            return selected_device(entry.path, sim=False).is_sim
        except Exception:
            return False

    def _sim_switch_info(self) -> tuple[bool, str | None]:
        if self.entry is None or self._wizard is not None:
            return False, "Setup is running."
        if self._inherent_sim:
            return False, "This device has no real arm."
        if not self._managed:
            return True, "This agent cannot switch modes."
        if self._blocked:
            return True, "Hardware release not confirmed. Restart the agent."
        return True, None

    def sim_switch_info(self) -> tuple[bool, str | None]:
        with self._lock:
            return self._sim_switch_info()

    def _first_setup(self) -> bool:
        """The arm that runs is a built-in one, and this computer has no other device."""
        entry = self.entry
        return (
            entry is not None
            and entry.path.parent.resolve() == paths.BUILTIN_DEVICES.resolve()
            and paths.needs_setup()
        )

    @staticmethod
    def _uncalibrated(entry: paths.DeviceEntry | None) -> list[str]:
        """The arms whose calibration file is not there: Connect would refuse them. Whether a
        file fits its arm is only known when the motors are read."""
        try:
            device = config.load_device(entry.path) if entry is not None else None
        except (OSError, ValueError):
            return []  # another message tells of a broken file
        if device is None:
            return []
        root = Path(device.calibration_dir or calibfiles.lerobot_root()).expanduser()
        return [
            role
            for role, arm in (("follower", device.robot), ("leader", device.teleop))
            if arm.type not in ("mock", "sim")
            and not calibfiles.current_path(root, role, arm.id).is_file()
        ]

    def public_config(self) -> dict:
        needs_setup, uncalibrated = self._first_setup(), self._uncalibrated(self.entry)
        with self._lock:
            switch_available, switch_reason = self._sim_switch_info()
            return {
                **self._worker.public_config(),
                **self._mode_info_locked(),
                "needs_setup": needs_setup,
                "uncalibrated": uncalibrated,
                "setup_cancel": self._wizard is not None and self.entry is not None,
                "setup_profile": self._setup_profile,
                "setup_id": None if self._wizard is None else self._wizard.id,
                "sim_switch_available": switch_available,
                "sim_switch": switch_reason,
            }

    def benchmark_samples(self, after: int = 0) -> dict:
        with self._lock:
            reader = getattr(self._worker, "benchmark_samples", None)
            generation = self._generation
        if reader is None:
            return {
                "generation": generation,
                "next_seq": after,
                "dropped": 0,
                "rss_current_mb": None,
                "rss_peak_mb": None,
                "samples": [],
            }
        return {**reader(after), "generation": generation}

    def _check_available(self) -> None:
        if self._transitioning or self._closing:
            raise RuntimeConflict("A mode change is in progress. Wait a moment.")
        if self._blocked:
            raise RuntimeConflict("Hardware release not confirmed. Restart the agent.")

    @contextlib.contextmanager
    def operation(self, *, setup: bool = False):
        with self._lock:
            self._check_available()
            if self._root_changing:
                raise OperationRunning("Dataset folders are changing. Wait a moment.")
            if setup and self._wizard is None:
                raise RuntimeConflict("The agent is in run mode.")
            if setup and self._client_gone_pending:
                raise RuntimeConflict("The previous panel is releasing calibration.")
            if not setup and self._wizard is not None:
                raise RuntimeConflict("Finish setup first.")
            owner = self._wizard if setup else self._worker
            self._operations += 1
        try:
            yield owner
        finally:
            with self._lock:
                self._operations -= 1

    @contextlib.contextmanager
    def _exclusive_live_root(self):
        """Exclusive gate for live dataset-root changes. Refuses immediately when any foreground
        operation is running and blocks new operations while active, without affecting E-STOP."""
        with self._lock:
            self._check_available()
            if self._wizard is not None:
                raise RuntimeConflict("Finish setup first.")
            if self._operations:
                raise OperationRunning("Another operation is still running. Wait a moment.")
            if self._root_changing:
                raise OperationRunning("Dataset folders are changing. Wait a moment.")
            worker = self._worker
            self._root_changing = True
        try:
            yield worker
        finally:
            with self._lock:
                self._root_changing = False

    def wizard_call(self, method: str, *args):
        with self.operation(setup=True) as wizard:
            return getattr(wizard, method)(*args)

    def switch_target(
        self,
        to: str,
        leave: str | None,
        scene: str | None = None,
        *,
        assistant: dict | None = None,
        gone: threading.Event | None = None,
        draft=None,
        undo: str | None = None,
    ) -> str:
        """Go to the simulated or the real arm: park, let go, change. With ``scene`` the simulated
        arm gets another scene. Progress is in the status."""
        if scene is None and assistant is None and undo is None:
            self._require_managed()
        return self._switch.start(
            to, leave, scene, assistant=assistant, gone=gone, draft=draft, undo=undo
        )

    def submit(self, cmd: Command) -> Future:
        if (future := self._switch.admit(cmd)) is not None:
            return future
        message = "The arm is being switched. Wait a moment, or press Stop."
        return self._completed(
            ErrorMsg(id=cmd.id, cmd=cmd.type.value, code=ErrorCode.BUSY, message=message)
        )

    @property
    def person_commands(self) -> int:
        return self._switch.commands

    @property
    def interruptions(self) -> int:
        return self._switch.interruptions

    def commands_running(self) -> bool:
        with self._lock:
            return any(not future.done() for future in self._commands)

    def submit_for_switch(self, cmd: Command) -> Future:
        """Past the gate that keeps others out while the arm is being switched."""
        with self._lock:
            try:
                self._check_available()
            except RuntimeConflict as exc:
                return self._completed(
                    ErrorMsg(id=cmd.id, cmd=cmd.type.value, code=ErrorCode.BUSY, message=str(exc))
                )
            if "assistant" in cmd.args and "person_stops" in cmd.args:
                why = None
                if cmd.args["person_stops"] != self._person_stops:
                    why = assisted.STOPPED
                elif cmd.args.get("generation") != self._generation:
                    why = assisted.CHANGED
                elif not self._clients:
                    why = assisted.NOT_ALLOWED
                if why is not None:
                    return self._completed(
                        ErrorMsg(id=cmd.id, cmd=cmd.type.value, code=ErrorCode.BUSY, message=why)
                    )
            self._commands = {fut for fut in self._commands if not fut.done()}
            future = self._worker.submit(cmd)
            if not future.done():
                self._commands.add(future)
            return future

    @staticmethod
    def _completed(reply: Ack | ErrorMsg) -> Future:
        future = Future()
        future.set_result(reply)
        return future

    def _safety_request(self, cmd_id: str, *, estop: bool, person: bool = True) -> Future:
        name = "estop" if estop else "stop"
        with self._lock:
            if self._blocked:
                self._estop_pending |= estop
                return self._completed(
                    ErrorMsg(
                        id=cmd_id,
                        cmd=name,
                        code=ErrorCode.INTERNAL,
                        message="Hardware release could not be confirmed.",
                    )
                )
            if self._transitioning:
                # A handoff is admitted only when motion is impossible. Save the latch for the
                # next worker, or keep it if the transition fails and setup stays open.
                self._estop_pending |= estop
                return self._completed(Ack(id=cmd_id, cmd=name))
            worker = self._worker
            request = worker.request_estop if estop else worker.request_stop
            if not person and self._wizard is None:
                request = functools.partial(request, person=False)
            if self._wizard is None:
                # The run worker enqueues a fast request and wakes its control thread. Never
                # send this via the shared HTTP thread pool, which can be busy with disk work.
                self._commands = {fut for fut in self._commands if not fut.done()}
                future = request(cmd_id)
                if not future.done():
                    self._commands.add(future)
                return future
            self._operations += 1

        # The wizard may be closing a serial session. Keep the ASGI loop responsive and
        # continue the safety operation even if the HTTP client times out or goes away.
        future = Future()
        future.set_running_or_notify_cancel()

        def stop_setup() -> None:
            try:
                reply = request(cmd_id).result()
            except Exception as exc:
                with self._lock:
                    self._operations -= 1
                future.set_exception(exc)
            else:
                with self._lock:
                    self._operations -= 1
                future.set_result(reply)

        try:
            threading.Thread(target=stop_setup, name="armlab-setup-stop", daemon=True).start()
        except RuntimeError:
            stop_setup()
        return future

    def stop_worker_motion(self, cmd_id: str) -> Future:
        """A stop that belongs to the switch itself, and does not give it up."""
        return self._safety_request(cmd_id, estop=False)

    @property
    def person_stops(self) -> int:
        """How often a person pressed Stop or E-STOP, whatever arm or setup was open then."""
        return self._person_stops

    @property
    def person_estops(self) -> int:
        """How many of them were an E-STOP."""
        return self._person_estops

    def request_estop(self, cmd_id: str) -> Future:
        with self._lock:
            self._person_stops += 1
            self._person_estops += 1
        self._switch.cancel("Emergency stop.")
        return self._safety_request(cmd_id, estop=True)

    def request_stop(self, cmd_id: str, *, person: bool = True) -> Future:
        """``person``: False when an AI app asked for it."""
        with self._lock:
            self._person_stops += person
        self._switch.cancel("Stopped.")
        return self._safety_request(cmd_id, estop=False, person=person)

    def assistant_gone(self, call: str) -> None:
        """Nobody waits for this call of an AI app any more."""
        self._switch.cancel("Nobody waits for this call any more.", call=call)
        with self._lock:
            if self._wizard is None:
                self._worker.assistant_gone(call)

    def set_clients(self, n: int) -> None:
        with self._lock:
            self._clients = n
            self._worker.set_clients(n)

    def client_gone(self) -> None:
        if self._switch.cancel("The panel that had control was closed."):
            self.stop_worker_motion("client-gone")  # whoever could stop it has just left
        with self._lock:
            worker = self._worker
            if self._transitioning:
                self._client_gone_pending = True
                return
            if self._wizard is None:
                worker.client_gone()  # The run worker only sets a flag.
                return
            if self._client_gone_pending:
                return
            self._client_gone_pending = True
            self._operations += 1

        def release() -> None:
            try:
                worker.client_gone()
            finally:
                with self._lock:
                    self._client_gone_pending = False
                    self._operations -= 1

        # A calibration can be inside a serial call. Never block status pushes or other
        # viewers' safety requests while the previous panel's calibration closes.
        try:
            threading.Thread(target=release, name="armlab-setup-release", daemon=True).start()
        except RuntimeError:
            release()

    def recording_dataset(self) -> str | None:
        # JobManager may call this while holding its own lock. Never acquire the runtime lock.
        worker = self._worker
        return worker.recording_dataset() if hasattr(worker, "recording_dataset") else None

    def model_running(self) -> bool:
        # Like recording_dataset: called under the lock of the JobManager.
        worker = self._worker
        return worker.policy_running() if hasattr(worker, "policy_running") else False

    def datasets(self) -> list[dict]:
        with self._lock:
            if self._wizard is not None or self._transitioning:
                return []
        with self.operation() as worker:
            return worker.datasets()

    def delete_dataset(self, name: str, dataset_id: str | None = None) -> Path:
        with self.operation() as worker:
            return worker.delete_dataset(name, dataset_id)

    def dataset_path(self, dataset_id: str) -> Path:
        with self.operation() as worker:
            return worker.dataset_path(dataset_id)

    def camera_jpeg(self) -> bytes | None:
        with self._lock:
            if self._wizard is not None or self._transitioning:
                return None
        with self.operation() as worker:
            return worker.camera_jpeg()

    def take_preview(self, token: str | None) -> tuple[list[float], list[bytes]] | None:
        with self.operation() as worker:
            return worker.take_preview(token)

    def preview_owner(self) -> WorkerLike | None:
        with self._lock:
            if self._transitioning or self._blocked or not self._worker.preview_active():
                return None
            return self._worker

    def extra_preview_owner(self) -> WorkerLike | None:
        """For the other cameras: they have pictures also while the primary one has none."""
        with self._lock:
            if self._transitioning or self._blocked or self._wizard is not None:
                return None
            return self._worker

    def is_preview_owner(self, worker: WorkerLike) -> bool:
        with self._lock:
            return not self._transitioning and not self._blocked and worker is self._worker

    @contextlib.contextmanager
    def _transition(self, *, setup: bool, cancel: bool = False):
        if self._switch.active and not self._switch.mine():
            raise RuntimeConflict("The arm is being switched. Wait a moment.")
        with self._lock:
            self._check_available()
            if (self._wizard is not None) != setup:
                raise RuntimeConflict("The agent is not in the required mode.")
            if (
                self._operations
                or self._root_changing
                or any(not fut.done() for fut in self._commands)
            ):
                raise OperationRunning("Another operation is still running. Wait a moment.")
            if setup:
                if cancel:
                    if self.entry is None:
                        raise RuntimeConflict("First-time setup cannot be cancelled.")
                    if self._saved is not None:
                        raise RuntimeConflict("The device was saved. Retry Save to finish setup.")
                if reason := self._wizard.switch_refusal(allow_calibration=cancel):
                    raise RuntimeConflict(reason)
            elif reason := self._worker.setup_refusal():
                raise RuntimeConflict(reason)
            self._transitioning = True
            self._transition_done.clear()
        try:
            yield
        finally:
            # If the handoff was refused before the old run worker stopped, latch the
            # emergency there; _publish_run handles successful run publications.
            while True:
                with self._lock:
                    if self._estop_pending and self._wizard is None and not self._blocked:
                        worker = self._worker
                        self._estop_pending = False
                    else:
                        self._transitioning = False
                        self._transition_done.set()
                        gone = self._client_gone_pending
                        self._client_gone_pending = False
                        break
                try:
                    self._latch(worker)
                except Exception:
                    log.exception("could not latch emergency stop after a refused transition")
                    with self._lock:
                        self._blocked = True
            if gone:
                self.client_gone()

    @staticmethod
    def _latch(worker: Worker) -> None:
        answer = worker.request_handoff_estop("mode-change-estop").result(timeout=5)
        if not isinstance(answer, Ack) or worker.snapshot().state is not State.ESTOP:
            raise RuntimeConflict("E-STOP could not be confirmed.")

    def _publish_run(self, entry: paths.DeviceEntry, worker: Worker, revision: str | None) -> None:
        inherent_sim = self._is_inherent_sim(entry)
        latched = False
        while True:
            with self._lock:
                if self._closing:
                    raise RuntimeConflict("The agent is shutting down.")
                if not self._estop_pending or latched:
                    worker.set_clients(self._clients)
                    self._worker = worker
                    self._wizard = None
                    self.entry = entry
                    self._inherent_sim = inherent_sim
                    self._generation += 1
                    self._datasets_generation += 1
                    self._device_revision = revision
                    self._estop_pending = False
                    self._setup_profile = None
                    self._saved = None
                    return
            self._latch(worker)
            latched = True

    @staticmethod
    def _stop_worker(worker: Worker, timeout: float | None = None) -> bool:
        try:
            return worker.shutdown() if timeout is None else worker.shutdown(timeout=timeout)
        except Exception:
            log.exception("worker shutdown failed")
            return False

    def _start_run(self, entry: paths.DeviceEntry) -> None:
        with self._lock:
            if self._closing:
                raise RuntimeConflict("The agent is shutting down.")
        # Read before the file is loaded: an edit in between is then seen as one, never missed. Not
        # under the lock, which STOP and E-STOP take.
        revision = self._current_device_revision(entry)
        worker = self._build_worker(entry)
        old_entry, old_mode, old_generation = self.entry, self.mode_info()["mode"], self.generation
        recorded = False
        try:
            with self._lock:
                if self._closing:
                    raise RuntimeConflict("The agent is shutting down.")
            worker.start()
            if worker.snapshot().worker_stale:
                raise RuntimeError("The new control worker did not start.")
            self.jobs.start(paused=True)
            if self._on_mode_change is not None:
                self._on_mode_change(entry, "run", old_generation + 1)
                recorded = True
            self._publish_run(entry, worker, revision)
            self.jobs.resume()
        except Exception:
            # No subsequent setup operation may open hardware until this candidate is gone.
            if not self._stop_worker(worker):
                with self._lock:
                    self._blocked = True
                    self._stranded = worker
            if recorded:
                try:
                    self._on_mode_change(old_entry, old_mode, old_generation)
                except Exception:
                    log.exception("could not restore the agent record")
                    with self._lock:
                        self._blocked = True
            raise

    def _require_managed(self) -> None:
        if not self._managed:
            raise RuntimeConflict("Mode changes are unavailable in this agent.")

    def save(self, body: dict) -> dict:
        if not self._managed:
            return self.wizard_call("save", body)
        with self._transition(setup=True):
            wizard = self._wizard
            assert wizard is not None
            if self._setup_profile is not None and (
                not body.get("update") or body.get("name") != self.entry.name
            ):
                raise WizardError("Update the current device when re-running setup.")
            if self._saved is not None and body == self._saved[0]:
                saved = self._saved[1]
            else:
                # After a successful file write with a failed worker start, allow edits
                # through the existing backup-preserving update path.
                save_body = body
                if self._saved is not None and body.get("name") == self._saved[1]["name"]:
                    save_body = {**body, "update": True}
                saved = wizard.save(save_body)
                self._saved = (dict(body), saved)
            old_sim, first = self.sim, self._setup_profile is None
            try:
                entry = paths.resolve_device(saved["path"])
                if first:  # the simulated arm made room for the real ones
                    self.sim = selected_device(entry.path, sim=False).is_sim
                self._start_run(entry)
            except Exception as exc:
                if self.sim != old_sim:
                    self.sim = old_sim
                    if self._on_mode_change is not None:
                        with contextlib.suppress(Exception):
                            self._on_mode_change(self.entry, "setup", self.generation)
                log.exception("could not activate the saved device")
                raise WizardError(
                    f"Device saved, but could not start it: {exc}. Try Save again."
                ) from exc
            return {**saved, "mode": "run"}

    @contextlib.contextmanager
    def _settings_change(self):
        self._require_managed()
        with self._transition(setup=False):
            if not self.jobs.pause_if_idle():
                raise RuntimeConflict("Finish queued or running jobs before changing settings.")
            try:
                yield
            finally:
                if not self._blocked and not self._closing:
                    self.jobs.resume()

    def save_training_limit(self, amount, revision, confirm_increase):
        with self._settings_change():
            settings.save_limit(amount, revision, confirm_increase=confirm_increase)
            return {}

    def read_settings(self):
        with self.operation() as worker:
            if not hasattr(worker, "device"):
                raise RuntimeConflict("Device settings are unavailable.")
            with self._lock:
                device = worker.device
                entry = self.entry
                running_rev = self._device_revision
            file_reason = settings.refusal(entry)
            changed_on_disk = False
            shown_device = device
            shown_rev = running_rev
            if file_reason is None and entry is not None:
                disk_rev = settings.revision(entry.path)
                if running_rev is not None and disk_rev != running_rev:
                    changed_on_disk = True
                    shown_rev = disk_rev
                    try:
                        shown_device = config.load_device(entry.path)
                    except Exception:
                        shown_device = device
            result = settings.read(
                entry, shown_device, self.safety or worker.safety, running=device
            )
            if file_reason is None and shown_rev is not None:
                result["device"]["revision"] = shown_rev
            result["device"]["changed_on_disk"] = changed_on_disk
            if file_reason is not None:
                live_reason = restart_reason = file_reason
            elif not self._managed:
                live_reason = restart_reason = "This agent cannot restart."
            else:
                live_reason = (
                    worker.live_settings_refusal()
                    if hasattr(worker, "live_settings_refusal")
                    else worker.setup_refusal()
                )
                restart_reason = (
                    "Simulation device settings are read-only."
                    if self.sim
                    else worker.setup_refusal()
                )
            if restart_reason is not None:
                result["device"].update(editable=False, reason=restart_reason)
            result["device"]["fields"] = {
                key: {
                    "needs": "live"
                    if not changed_on_disk and key in settings.LIVE
                    else "reconnect",
                    "locked": (
                        live_reason
                        if not changed_on_disk and key in settings.LIVE
                        else restart_reason
                    ),
                }
                for key in sorted(settings.EDITABLE)
            }
            result["storage"]["dataset_count"] = len(worker.datasets())
            return result

    def set_sim(self, sim: bool) -> dict:
        if not isinstance(sim, bool):
            raise ValueError("sim must be true or false")
        self._require_managed()
        with self._lock:
            self._check_available()
            if self._wizard is not None:
                raise RuntimeConflict("The agent is in setup mode.")
            if self._inherent_sim:
                raise RuntimeConflict("This device has no real arm.")
            if self.sim == sim:
                return {"sim": self.sim}
            state = self._worker.snapshot().state
        if state is State.ESTOP:
            raise RuntimeConflict("Unlock first.")
        if state is not State.DISCONNECTED:
            raise RuntimeConflict("Disconnect first to switch.")
        with self._settings_change():
            if self.sim == sim:
                return {"sim": self.sim}
            entry = self.entry
            if entry is None:
                raise RuntimeConflict("No device is loaded.")
            selected_device(entry.path, sim=sim)
            if sim and not config.sim_available():
                raise RuntimeConflict(SIM_INSTALL)
            if not self._stop_worker(self._worker):
                with self._lock:
                    self._blocked = True
                raise RuntimeConflict("Hardware release not confirmed. Restart the agent.")
            old_sim = self.sim
            self.sim = sim
            try:
                self._start_run(entry)
            except Exception as exc:
                self.sim = old_sim
                try:
                    self._start_run(entry)
                except Exception as recovery:
                    with self._lock:
                        self._blocked = True
                    if self._on_mode_change is not None:
                        with contextlib.suppress(Exception):
                            self._on_mode_change(entry, "run", self.generation)
                    raise RuntimeConflict("Recovery failed. Restart the agent.") from recovery
                raise RuntimeConflict(
                    f"Could not start {'simulation' if sim else 'real arm'}: {exc}"
                ) from exc
            return {"sim": self.sim}

    @staticmethod
    def _still(path: Path, revision: str) -> bool:
        """Whether the file is as it was written, and so may be put back."""
        try:
            return settings.revision(path) == revision
        except OSError:
            return False

    def _save_live_settings(self, changes: dict, revision: str) -> dict:
        self._require_managed()
        root_keys = {"datasets.write_root", "datasets.read_roots"}
        changes_roots = bool(changes.keys() & root_keys)
        with self._settings_lock:
            gate = self._exclusive_live_root() if changes_roots else self.operation()
            with gate as worker:
                if self._switch.active and not self._switch.mine():
                    raise RuntimeConflict("The arm is being switched. Wait a moment.")
                entry = self.entry
                if reason := settings.refusal(entry):
                    raise RuntimeConflict(reason)
                if hasattr(worker, "live_settings_refusal") and (
                    reason := worker.live_settings_refusal()
                ):
                    raise RuntimeConflict(reason)
                running_rev = self._device_revision

                def check_matches_running() -> None:
                    if running_rev is not None and (
                        revision != running_rev or settings.revision(entry.path) != running_rev
                    ):
                        raise settings.Conflict("The file changed. Reload settings.")

                written = ""

                def keep(text: str) -> None:
                    nonlocal written
                    written = text

                paused_jobs = False
                if changes_roots:
                    if not self.jobs.pause_if_idle():
                        raise RuntimeConflict(
                            "Finish queued or running jobs before changing settings."
                        )
                    paused_jobs = True
                try:
                    backup, changed = settings.save_device(
                        entry.path,
                        changes,
                        revision,
                        before_write=check_matches_running,
                        after_write=keep,
                    )
                    if not changed:
                        check_matches_running()
                    if changed:
                        # What was written, not the file: somebody may edit it at this moment.
                        new_rev = settings.text_revision(written)
                        try:
                            new_device = config.parse_device(written, entry.path)
                            worker.apply_settings(new_device, keys=frozenset(changed))
                        except Exception as exc:
                            if not self._still(entry.path, new_rev):
                                raise RuntimeConflict(f"{exc}. {EDITED}") from exc
                            if backup is not None:
                                try:
                                    settings.restore_backup(entry.path, backup)
                                except Exception as restore_exc:
                                    log.exception(
                                        "could not restore device backup after failed live apply"
                                    )
                                    raise RuntimeConflict(
                                        f"Could not apply settings ({exc}), and restoring the "
                                        f"previous device file failed ({restore_exc}). Check "
                                        f"{entry.path.name} and restart the agent."
                                    ) from exc
                            raise RuntimeConflict(str(exc)) from exc
                        with self._lock:
                            self._device_revision = new_rev
                            if set(changed) & root_keys:
                                self._datasets_generation += 1
                finally:
                    if paused_jobs and not self._blocked and not self._closing:
                        self.jobs.resume()
                return {
                    "backup": backup.name if backup else None,
                    "changed": changed,
                    "applied": "live",
                }

    def _edited(self, entry: paths.DeviceEntry | None) -> bool:
        """Whether the device file differs from what is in use."""
        with self._lock:
            running = self._device_revision
        if entry is None or running is None or settings.refusal(entry) is not None:
            return False
        return settings.revision(entry.path) != running

    def save_settings(self, changes: dict, revision: str) -> dict:
        with self._lock:
            entry = self.entry
        if (
            not self._edited(entry)
            and isinstance(changes, dict)
            and changes
            and not (changes.keys() - settings.LIVE)
        ):
            return self._save_live_settings(changes, revision)
        if self.sim:
            raise RuntimeConflict("Simulation device settings are read-only.")
        with self._settings_lock:
            with self._settings_change():
                entry = self.entry
                if reason := settings.refusal(entry):
                    raise RuntimeConflict(reason)
                stopped = False

                def stop():
                    nonlocal stopped
                    if not self._stop_worker(self._worker):
                        with self._lock:
                            self._blocked = True
                        raise RuntimeConflict("Hardware release not confirmed. Restart the agent.")
                    stopped = True

                backup, written = None, ""

                def keep(text: str) -> None:
                    nonlocal written
                    written = text

                try:
                    backup, changed = settings.save_device(
                        entry.path, changes, revision, before_write=stop, after_write=keep
                    )
                    if not changed and self._edited(entry):
                        stop()  # nothing to write, but the file is not in use yet
                    if stopped:
                        self._start_run(entry)
                except Exception as exc:
                    if not stopped:
                        raise
                    ours = backup and self._still(entry.path, settings.text_revision(written))
                    try:
                        if ours:
                            settings.restore_backup(entry.path, backup)
                        if self._blocked:
                            raise RuntimeConflict("Worker shutdown failed.")
                        self._start_run(entry)
                    except Exception as recovery:
                        with self._lock:
                            self._blocked = True
                        raise RuntimeConflict(
                            "Recovery failed. Check the device file and restart the agent."
                        ) from recovery
                    if backup and not ours:
                        raise RuntimeConflict(f"Could not start. {EDITED}") from exc
                    if backup:
                        raise RuntimeConflict(
                            "Could not start. The previous settings were restored."
                        ) from exc
                    raise
                return {
                    "backup": backup.name if backup else None,
                    "changed": changed,
                    "applied": "restart" if stopped else "live",
                }

    def begin_setup(self) -> dict:
        first = self._first_setup()
        if self.sim and not first:
            raise RuntimeConflict("Simulation cannot enter hardware setup.")
        self._require_managed()
        with self._transition(setup=False):
            entry = self.entry
            if not first and (
                entry is None
                or entry.builtin
                or entry.path.parent.resolve() != paths.devices_dir().resolve()
            ):
                raise RuntimeConflict(
                    "The demo, or a device file outside the devices folder, cannot be set up here."
                )
            old = self._worker
            if not self.jobs.pause_if_idle():
                raise RuntimeConflict("Finish queued or running jobs before running setup.")
            try:
                if self._on_mode_change is not None:
                    self._on_mode_change(entry, "setup", self.generation + 1)
            except OSError as exc:
                self.jobs.resume()
                raise WizardError(str(exc)) from exc
            if not self._stop_worker(old):
                if self._on_mode_change is not None:
                    try:
                        self._on_mode_change(entry, "run", self.generation)
                    except Exception:
                        log.exception("could not restore the agent record")
                with self._lock:
                    self._blocked = True
                raise RuntimeConflict("Hardware release not confirmed. Restart the agent.")
            try:
                device = old.device
                pretend = self._mock_bench if first else device.is_mock
                wizard = MockBench().wizard(persist_mock=True) if pretend else Wizard()
                profile = None
                if not first:
                    profile = old.public_config()
                    profile["calibration_dir"] = device.calibration_dir
                    profile["name"] = entry.name
                    wizard.prepare_update(device)
            except Exception as exc:
                try:
                    self._start_run(entry)
                except Exception:
                    with self._lock:
                        self._blocked = True
                    log.exception("could not restore run mode")
                raise WizardError(f"Could not open setup: {exc}") from exc
            with self._lock:
                if self._closing:
                    raise RuntimeConflict("The agent is shutting down.")
                self._worker = SetupWorker(wizard)
                self._worker.set_clients(self._clients)
                self._wizard = wizard
                self._setup_profile = profile
                self._generation += 1
            return {"mode": "setup"}

    def cancel_setup(self) -> dict:
        self._require_managed()
        with self._transition(setup=True, cancel=True):
            assert self._wizard is not None
            self._wizard.emergency("Setup cancelled")
            if reason := self._wizard.switch_refusal():
                raise RuntimeConflict(reason)
            try:
                self._start_run(self.entry)
            except Exception as exc:
                log.exception("could not restore run mode")
                raise WizardError(f"Could not return to the device: {exc}") from exc
            return {"mode": "run"}

    def shutdown(self) -> None:
        with self._lock:
            self._closing = True
        if self._switch.cancel("The agent is shutting down."):
            self._switch.join(TRANSITION_SHUTDOWN_TIMEOUT_S)
        timed_out = not self._transition_done.wait(TRANSITION_SHUTDOWN_TIMEOUT_S)
        if timed_out:
            log.warning("mode transition did not finish before shutdown; closing active owner")
        with self._lock:
            wizard, worker, stranded = self._wizard, self._worker, self._stranded
        if self.jobs is not None:
            self.jobs.stop()
        timeout = TRANSITION_SHUTDOWN_TIMEOUT_S if timed_out else None
        if wizard is not None:
            if timed_out:
                cleanup = threading.Thread(
                    target=wizard.emergency,
                    args=("The setup page stopped",),
                    name="armlab-shutdown-setup",
                    daemon=True,
                )
                cleanup.start()
                cleanup.join(timeout)
                if cleanup.is_alive():
                    log.error("setup hardware release did not finish during shutdown")
            else:
                wizard.emergency("The setup page stopped")
        elif self._managed:
            self._stop_worker(worker, timeout)
        if stranded is not None:
            self._stop_worker(stranded, timeout)
