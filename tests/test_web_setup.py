"""The setup window: what is left to do, why a step is closed, and calibrating an arm."""

import re

from tests import panel_page
from tests.test_web_static import STATIC, _run_panel_script

HTML = panel_page.html()
MODAL = HTML[HTML.index('class="setup-overlay"') :]

READY = """
    view.connected = view.statusReady = view.operator = true;
    view.status = { mode: "setup", generation: 1, state: "DISCONNECTED" };
    view.cfg = { mode: "setup", setup: true, generation: 1, setup_cancel: true,
      setup_profile: { name: "bench" } };
    globalThis.document = { querySelector: () => null };
    view.$nextTick = (fn) => fn();
    const calls = [];
    view.setupApi = async (method, path, body) => {
      calls.push([method, path, body]); return { ok: true, matches: [], files: [], devices: [],
        follower: ["f"], leader: ["l"] };
    };
    const s = view.setup;
    const port = (device) => ({ device, serial: "S", description: "" });
    const moved = (by) => ({ raw: 2048, deg: 0, min: 2048, max: 2048 + by, min_deg: 0,
      max_deg: by * 360 / 4096 });
    const cal = (state, joints = {}, more = {}) => ({ role: "follower", state, homed: true,
      full_turn: ["wrist_roll"], warnings: [], message: "", joints: {
        shoulder_pan: moved(1000), shoulder_lift: moved(1000), elbow_flex: moved(1000),
        wrist_flex: moved(1000), gripper: moved(1000), wrist_roll: { raw: 5, deg: 0 },
        ...joints }, ...more });
"""


def run(body: str) -> None:
    _run_panel_script(READY + body)


# ------------------------------------------------------------------------ steps


def test_next_says_why_it_is_off():
    run(
        """
    assert.equal(view.setupNextReason(), T.setup.needArms(["follower", "leader"]));
    s.roles = { follower: port("a") };
    assert.equal(view.setupNextReason(), T.setup.needArms(["leader"]));
    view.setupNext();
    assert.equal(s.step, "ports");
    s.roles.leader = port("b");
    assert.equal(view.setupNextReason(), "");
    view.setupNext();
    assert.equal(s.step, "cameras");
    s.step = "save";
    s.followerId = "f"; s.leaderId = "l"; s.mode = "new"; s.name = " ";
    assert.equal(view.setupNextReason(), T.setup.needName);
    s.name = "bench";
    s.drafts = [{ path: "0", lerobot: { ok: false } }];
    assert.equal(view.setupNextReason(), T.setup.cameraRefused);
    s.drafts = [];
    assert.equal(view.setupNextReason(), "");
    assert.equal(view.setupCanSave(), true);
    s.leaderId = "";
    assert.equal(view.setupNextReason(), T.setup.needId("leader"));
    """
    )


def test_save_never_looks_open_while_it_would_do_nothing():
    run(
        """
    s.step = "save"; s.roles = { follower: port("a"), leader: port("b") };
    s.followerId = "f"; s.leaderId = "l"; s.name = "bench";
    for (const change of [() => { s.checking.leader = true; }, () => { s.busy = true; },
      () => { view.status.worker_stale = true; }, () => { view.connected = false; }]) {
      change();
      assert.equal(view.setupCanSave(), false);
      assert.notEqual(view.setupNextReason(), "");
      s.checking.leader = s.busy = view.status.worker_stale = false; view.connected = true;
    }
    """
    )


def test_a_running_calibration_keeps_the_steps_closed():
    run(
        """
    s.roles = { follower: port("a"), leader: port("b") };
    s.step = "calibration";
    view.setupCalOpen("follower");
    view.setupGo("save");
    assert.equal(s.step, "save");  // nothing runs yet: leaving it is free
    assert.equal(s.cal.role, null);
    s.step = "calibration";
    view.setupCalOpen("follower");
    for (const state of ["ready", "recording", "recorded"]) {
      view.setupCalShow(cal(state));
      view.setupGo("ports");
      assert.equal(s.step, "calibration", state);
      assert(view.setupSteps().every((x) => x.closed), state);
    }
    view.setupCalShow(cal("saved", {}, { result: { id: "x", path: "/x" } }));
    view.setupGo("ports");
    assert.equal(s.step, "ports");
    clearTimeout(calPoll);
    """
    )


def test_arms_are_read_when_the_step_opens_but_never_from_a_tab_without_control():
    run(
        """
    s.roles = { follower: port("a"), leader: port("b") };
    view.operator = false;
    await view.setupGo("calibration");
    assert.equal(calls.length, 0);
    view.operator = true;
    s.step = "ports";
    await view.setupGo("calibration");
    assert.deepEqual(calls.map((c) => c[2].role), ["follower", "leader"]);
    s.step = "ports";
    await view.setupGo("calibration");
    assert.equal(calls.length, 2);  // known already
    """
    )


# ----------------------------------------------------------------------- one arm


def test_each_arm_has_one_result_and_only_one_main_button():
    run(
        """
    const arm = (role) => view.setupArm(role);
    assert.equal(arm("follower").state, "unplugged");
    s.roles = { follower: port("a"), leader: port("b") };
    assert.equal(arm("follower").state, "unread");
    s.check.follower = { matches: [], files: [] };
    s.check.leader = { matches: [], files: [] };
    assert.equal(arm("follower").state, "needs");
    assert.equal(arm("follower").main, true);
    assert.equal(arm("leader").main, false);
    s.check.follower = { matches: ["f"], files: [] };
    s.followerId = "f";
    assert.equal(arm("follower").state, "ready");
    assert.equal(arm("leader").main, true);
    s.followerId = "other";
    assert.equal(arm("follower").state, "choose");
    assert.equal(arm("follower").text, T.setup.calibNotThis("other"));
    s.checkError.follower = "no answer";
    assert.equal(arm("follower").state, "error");
    assert.equal(arm("follower").text, "no answer");
    s.checking.follower = true;
    assert.equal(arm("follower").state, "reading");
    """
    )


def test_a_port_problem_is_told_at_its_arm():
    run(
        """
    view.setupApi = async () => ({ ok: false, error: "two ports disappeared" });
    await view.setupIdentify("leader", "removed");
    assert.equal(s.portError.leader, "two ports disappeared");
    assert.equal(s.error, "");
    view.setupApi = async () => ({ ok: true, ports: [], roles: {}, pending: "leader" });
    await view.setupIdentify("leader", "start");
    assert.equal(s.portError.leader, "");
    """
    )


# ------------------------------------------------------------------- calibrating


def test_joint_progress_from_calibration_status():
    run(
        """
    s.cal.role = "follower";
    s.cal.status = cal("recording", { shoulder_pan: moved(0), elbow_flex: moved(99),
      wrist_flex: moved(100) });
    const states = Object.fromEntries(view.setupCalRows().map((r) => [r.name, r.state]));
    assert.deepEqual(states, { shoulder_pan: "still", shoulder_lift: "ok", elbow_flex: "small",
      wrist_flex: "ok", wrist_roll: "skip", gripper: "ok" });
    const p = view.setupCalProgress();
    assert.equal(p.done, 3);
    assert.equal(p.total, 5);
    assert.equal(p.reason, T.setup.calStill(["Base rotation"]));
    assert.equal(p.small, T.setup.calSmall(["Elbow"]));
    """
    )
    source = (STATIC.parents[1] / "calibsession.py").read_text(encoding="utf-8")
    limit = re.search(r"^MIN_RANGE = (\d+)", source, re.M).group(1)
    script = (STATIC / "js/setup.js").read_text(encoding="utf-8")
    assert f"const CAL_MIN_RANGE = {limit};" in script


def test_done_stays_off_until_every_joint_moved():
    run(
        """
    s.cal.role = "follower";
    s.cal.status = cal("recording", { gripper: moved(0) });
    assert.equal(view.setupCalMain().reason, T.setup.calStill(["Gripper"]));
    await view.setupCalNext();
    assert.equal(calls.length, 0);
    s.cal.status = cal("recording", { gripper: moved(40) });
    assert.equal(view.setupCalMain().reason, "");
    await view.setupCalNext();
    assert.equal(calls[0][1], "/api/setup/calibrate/finish");
    clearTimeout(calPoll);
    """
    )


def test_follower_start_needs_the_holding_box():
    run(
        """
    view.setupCalOpen("follower");
    assert.equal(view.setupCalMain().reason, T.setup.calHoldFirst);
    await view.setupCalNext();
    assert.equal(calls.length, 0);
    s.cal.held = true;
    view.status.stops = 3; // a stop that comes later than this press refuses the start
    await view.setupCalNext();
    assert.deepEqual(calls[0],
      ["POST", "/api/setup/calibrate/start", { role: "follower", stops: 3 }]);
    clearTimeout(calPoll);
    """
    )


def test_a_double_click_does_not_pass_two_calibration_steps():
    """The main button stays in its place: the second click was meant for the first label."""
    run(
        """
    view.setupCalOpen("follower");
    s.cal.held = true;
    view.setupApi = async (method, path) => {
      calls.push(path);
      return cal("ready", {}, { ok: true });
    };
    await view.setupCalNext({ detail: 1 });
    await view.setupCalNext({ detail: 2 });
    assert.deepEqual(calls, ["/api/setup/calibrate/start"]);
    clearTimeout(calPoll);
    """
    )


def test_leaving_waits_for_a_calibration_that_is_starting():
    """The answer can say that the arm is limp: its window must still be there."""
    run(
        """
    s.roles = { follower: port("a"), leader: port("b") };
    s.step = "calibration";
    view.setupCalOpen("follower");
    s.cal.held = true;
    let answer;
    view.setupApi = () => new Promise((done) => { answer = done; });
    const start = view.setupCalNext();
    assert(view.setupSteps().every((x) => x.closed));
    await view.setupGo("ports");
    await view.setupCalClose();
    assert.equal(s.step, "calibration");
    assert.equal(s.cal.role, "follower");
    answer(cal("ready", {}, { ok: true }));
    await start;
    assert.equal(view.setupCalView(), "middle");
    clearTimeout(calPoll);
    """
    )


def test_the_moving_joint_is_the_one_that_moved_most():
    run(
        """
    s.cal.role = "follower";
    const at = (joints) => cal("recording", Object.fromEntries(Object.entries(joints)
      .map(([k, raw]) => [k, { ...moved(500), raw }])));
    view.setupCalShow(at({ elbow_flex: 2048, gripper: 2048 }));
    assert.equal(calPose.moving, "");
    view.setupCalShow(at({ elbow_flex: 2150, gripper: 2052 }));
    assert.equal(calPose.moving, "elbow_flex");
    assert.equal(view.setupCalRows().find((r) => r.moving).name, "elbow_flex");
    view.setupCalShow(cal("recorded"));
    assert.equal(calPose.moving, "");
    clearTimeout(calPoll);
    """
    )


def test_calibration_that_ended_after_the_middle_pose_says_what_to_do():
    run(
        """
    s.roles = { follower: port("a"), leader: port("b") };
    s.step = "calibration";
    view.setupCalOpen("follower");
    view.setupCalShow(cal("cancelled", {}, { message: "emergency stop" }));
    assert.equal(view.setupCalView(), "stopped");
    assert.equal(view.setupCalMain().label, T.setup.calAgain);
    await view.setupCalNext();
    assert.equal(view.setupCalView(), "prepare");  // from the first step, with a new promise
    assert.equal(s.cal.held, false);
    view.setupCalShow(cal("cancelled"));
    await view.setupCalClose();
    assert.equal(s.cal.role, null);
    assert.equal(calls.at(-1)[1], "/api/setup/calibration/check");  // the card tells the truth
    // before the middle pose nothing changed: back to the arms at once
    view.setupCalOpen("follower");
    view.setupApi = async () => ({ ...cal("cancelled"), homed: false, ok: true });
    s.cal.status = cal("ready");
    await view.setupCalCancel();
    assert.equal(s.cal.role, null);
    """
    )


def test_leaving_the_calibration_stops_its_3d_view():
    run(
        """
    let stopped = 0;
    globalThis.window = { armlabMount3d: () => Promise.resolve(() => stopped++) };
    s.cal.role = "follower";
    view.setupMount3d({ dataset: {} });
    view.setupCalClose();
    await null; await null;
    assert.equal(stopped, 1);
    s.cal.role = "leader";
    view.setupMount3d({ dataset: {} });
    view.resetSetup();
    await null; await null;
    assert.equal(stopped, 2);
    """
    )
    viewer = (STATIC / "js/arm3d/viewer.mjs").read_text(encoding="utf-8")
    assert ".disconnect()" in viewer and "forceContextLoss()" in viewer


# ------------------------------------------------------------------------- page


def test_setup_dialog_keeps_estop_in_every_step():
    """Outside the part that scrolls and outside every fieldset: those can be disabled."""
    head = MODAL[: MODAL.index('class="setup-scroll"')]
    assert '@click="estop()"' in head
    assert "<fieldset" not in head[: head.index('@click="estop()"')]
    assert 'class="setup-foot"' in MODAL
    assert "javascript:" not in MODAL
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert re.search(r"\.setup-foot \{[^}]*flex: none", css)


def test_the_write_question_is_next_to_its_arm():
    assert ":data-confirm=\"'setup-write:' + role\"" in MODAL
    assert "setup.writeAsk?.role === role" in MODAL


def test_span_warning_checked_only_when_both_ids_are_set_and_shown_in_page():
    run(
        """
    s.followerId = "f1"; s.leaderId = "";
    await view.setupCheckSpan();
    assert.equal(calls.length, 0);
    assert.deepEqual(s.spanWarnings, []);

    view.setupApi = async (method, path) => {
      calls.push([method, path]);
      return { ok: true, warnings: [{ joint: "elbow_flex", narrower: "follower",
        message: "elbow_flex: the follower covers 120°, the leader 193°." }] };
    };
    s.leaderId = "l1";
    await view.setupCheckSpan();
    assert.deepEqual(calls, [["GET", "/api/setup/calibration/span?follower_id=f1&leader_id=l1"]]);
    assert.equal(s.spanWarnings.length, 1);
    assert.equal(s.spanWarnings[0].narrower, "follower");
    """
    )
    assert "setup.spanWarnings" in MODAL
    assert "setupCalOpen(w.narrower)" in MODAL


def test_the_file_that_was_pressed_is_written_also_when_two_have_its_name():
    run(
        """
    view.status.stops = 3;
    await view.setupWriteFile({ role: "follower", id: "same", path: "/b/same.json" });
    assert.deepEqual(calls[0], ["POST", "/api/setup/calibration/write",
      { role: "follower", id: "same", path: "/b/same.json", stops: 3 }]);
    """
    )
    assert "writeAsk = { role, id: f.id, path: f.path }" in MODAL
