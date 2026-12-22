"""The Run page: one button that is always the next step to a model that drives the arm."""

from __future__ import annotations

from tests import panel_page
from tests.test_web_static import _run_panel_script

HTML = panel_page.html()
READY = """
    view.operator = true; view.connected = true; view.page = "run";
    const sent = [], posted = [];
    view.cmd = async (type, args) => { sent.push([type, args]); return { type: "ack" }; };
    view.postModel = async (path, body) => { posted.push([path, body]); return true; };
    view.loadRun = async () => {};
    const row = (more = {}) => ({ id: "0123456789ab", dataset: "pencil", steps: 20000,
      downloaded: true, problem: null, job: null, tries: [], ...more });
    view.runRows = [row()]; view.runLoaded = true; view.runPick = "0123456789ab";
    const at = (state, policy = {}, job = {}) => {
      view.status = { state, job, policy: { model: "0123456789ab", state: "ready", ...policy } };
      view.observeRunStep(); };
    const release = () => { for (const t of timers.splice(0)) if (t.ms === MAIN_ACTION_WAIT_MS)
      t.fn(); };
    const step = () => { release(); const s = view.runStep(); return [s.key, s.enabled]; };
    const click = (detail = 1) => view.runNext({ detail });
"""


def run(body: str) -> None:
    _run_panel_script(READY + body)


def test_the_button_is_the_next_step():
    run("""
    const none = { model: null, state: "none" };
    view.runRows = [row({ downloaded: false })];
    at("DISCONNECTED", none); assert.deepEqual(step(), ["download", true]);
    view.runRows = [row({ downloaded: false, job: { id: "j", state: "running", progress: 0.42 } })];
    assert.deepEqual(step(), ["downloading", false]);
    assert.match(view.runStep().label, /42%/);
    view.runRows = [row()];
    assert.deepEqual(step(), ["load", true]);
    at("DISCONNECTED", { state: "loading" }); assert.deepEqual(step(), ["loading", false]);
    at("DISCONNECTED"); assert.deepEqual(step(), ["connect", true]);
    at("CONNECTING"); assert.deepEqual(step(), ["connecting", false]);
    at("IDLE", { start_problem: "not_at_start" }); assert.deepEqual(step(), ["home", true]);
    at("PARKING", {}, { phase: "to_start" }); assert.deepEqual(step(), ["moving", false]);
    at("IDLE", { at_start: true }); assert.deepEqual(step(), ["start", true]);
    at("POLICY", {}, { phase: "running" }); assert.deepEqual(step(), ["running", false]);
    assert.equal(view.stopEnabled(), true);
    """)


def test_what_is_in_the_way_is_said_and_the_button_waits():
    run("""
    const blocked = (state, policy) => { at(state, policy); const s = (release(), view.runStep());
      assert.equal(s.enabled, false, state); assert.ok(s.why, state); return s.why; };
    blocked("ESTOP"); blocked("TELEOP"); blocked("RECORDING");
    assert.match(blocked("IDLE", { start_problem: "calibration" }), /calibrat/i);
    assert.match(blocked("IDLE", { start_problem: "camera", at_start: true }), /camera/i);
    view.runRows = [row({ problem: "The model needs a camera named 'top'" })];
    assert.match(blocked("IDLE", { model: null, state: "none" }), /top/);
    view.runRows = [row()];
    view.operator = false;
    assert.ok(blocked("IDLE", { at_start: true }));
    view.runPick = null;
    assert.equal(view.runStep().enabled, false);
    """)


def test_a_failed_or_other_model_is_loaded_again():
    run("""
    at("IDLE", { state: "failed", message: "the model process ended (code 3)" });
    assert.deepEqual(step(), ["load", true]);
    assert.match(view.runStep().why, /code 3/);
    at("IDLE", { model: "ffffffffffff" });
    assert.deepEqual(step(), ["load", true]);
    await click();
    assert.deepEqual(posted, [["0123456789ab/load", undefined]]);
    assert.deepEqual(sent, []);
    """)


def test_the_first_move_after_loading_asks_and_the_next_do_not():
    run("""
    at("IDLE", { start_problem: "not_at_start" }); release();
    await click();
    assert.equal(view.confirmKey(), "run-move"); assert.deepEqual(sent, []);
    view.closeConfirms();
    await click(); await view.confirmRunMove();
    assert.equal(view.confirmKey(), "");
    assert.deepEqual(sent, [["policy_home", { model: "0123456789ab" }]]);
    at("IDLE", { at_start: true }); release();
    view.runSeconds = "25"; view.runLook = "1.5";
    await click();
    assert.deepEqual(sent[1], ["policy_start",
      { model: "0123456789ab", seconds: 25, look_every_s: 1.5 }]);
    // loaded again: somebody may have put something in the way meanwhile
    at("IDLE", { state: "none", model: null }); at("IDLE", { at_start: true }); release();
    await click();
    assert.equal(sent.length, 2); assert.equal(view.confirmKey(), "run-move");
    // the question belongs to this step: when it is not possible any more, it goes away
    at("ESTOP");
    assert.equal(view.confirmKey(), "");
    await view.confirmRunMove();
    assert.equal(sent.length, 2);
    """)


def test_a_double_click_never_does_two_steps():
    run("""
    view.runSafe = true;
    at("IDLE", { start_problem: "not_at_start" }); release();
    await click(1);
    at("IDLE", { at_start: true });      // it was almost there
    await click(2); await click(1);      // meant for the step before
    assert.deepEqual(sent.map(([type]) => type), ["policy_home"]);
    release(); await click(2);
    assert.equal(sent.length, 1);
    await click(1);
    assert.equal(sent[1][0], "policy_start");
    """)


def test_a_time_out_of_range_is_not_sent():
    run("""
    view.runSafe = true; at("IDLE", { at_start: true }); release();
    for (const bad of ["", "0", "301", "x"]) {
      view.runSeconds = bad;
      assert.equal(view.runStep().enabled, false, bad);
      await click();
    }
    assert.deepEqual(sent, []);
    """)


def test_a_result_is_asked_once_for_each_run():
    run("""
    at("IDLE", { attempt: null }); assert.equal(view.runAsked(), false);
    at("IDLE", { attempt: "aaaaaaaaaaaa", attempt_end: "time", attempt_s: 25 });
    assert.equal(view.runAsked(), true);
    await view.noteRun(true);
    assert.deepEqual(posted, [["0123456789ab/try", { attempt: "aaaaaaaaaaaa", worked: true }]]);
    view.runRows = [row({ tries: [{ id: "x", worked: false },
      { id: "aaaaaaaaaaaa", worked: true }] })];
    assert.equal(view.runAsked(), false);
    assert.equal(view.runScore(view.runRow()), "1 of 2 worked");
    assert.equal(view.runScore(row()), "");
    view.operator = false; at("IDLE", { attempt: "bbbbbbbbbbbb" });
    assert.equal(view.runAsked(), false);
    """)


def test_how_the_last_run_ended_is_shown():
    run("""
    at("IDLE", { attempt: "a", attempt_end: "problem", attempt_s: 3.2,
      message: "The model did not answer in time." });
    assert.match(view.runEnded(), /did not answer/);
    at("IDLE", { attempt: "a", attempt_end: "stop", attempt_s: 3.2 });
    assert.match(view.runEnded(), /3\\.2 s/);
    at("IDLE"); assert.equal(view.runEnded(), "");
    """)


def test_the_address_chooses_the_model_and_the_loaded_one_comes_first():
    run("""
    view.runRows = [row(), row({ id: "ffffffffffff" })];
    view.routeRun("ffffffffffff"); assert.equal(view.runPick, "ffffffffffff");
    view.runPick = null; at("IDLE", { model: "ffffffffffff" }); view.chooseRun();
    assert.equal(view.runPick, "ffffffffffff");
    view.runPick = null; at("IDLE", { model: null, state: "none" }); view.chooseRun();
    assert.equal(view.runPick, "0123456789ab");
    view.runPick = "eeeeeeeeeeee"; view.chooseRun();
    assert.equal(view.runRow(), null);          // named by the address, but not there
    """)


def test_the_page_shows_camera_arm_and_stop():
    card = HTML.split('<section class="panel runner"')[1].split("</section>")[0]
    assert '@click="stop()"' in card and '@click="runNext($event)"' in card
    assert 'data-confirm="run-move"' in card
    assert '#/run"' in HTML
    for part in ("camera", "arm"):
        head = HTML.split(f'<section class="panel {part}"')[1].split(">")[0]
        assert "CAMERA_PAGES.includes(page)" in head


def test_the_keys_of_a_recording_do_nothing_on_this_page():
    run("""
    const did = [];
    view.recordNext = () => did.push("next"); view.askRerecord = () => did.push("again");
    view.askStop = () => did.push("stop"); view.estop = () => did.push("estop");
    at("RECORDING", {}, { phase: "recording", dataset: "demo" });
    const press = (key, code = key) => view.onKey({ key, code, target: { tagName: "SELECT" },
      preventDefault() {} });
    for (const key of ["Enter", "ArrowRight", "ArrowLeft", "Escape"]) press(key);
    assert.deepEqual(did, []);
    press(" ", "Space");
    assert.deepEqual(did, ["estop"]);
    view.page = "record"; press("ArrowRight");
    assert.deepEqual(did, ["estop", "next"]);
    """)


def test_an_unknown_calibration_is_said():
    run("""
    at("IDLE", { start_problem: "not_at_start" });
    assert.equal(view.runUnchecked(), false);
    view.runRows = [row({ calibration_known: false })];
    assert.equal(view.runUnchecked(), true);
    """)
