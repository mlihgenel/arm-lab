"""Fewer steps before the arm moves: free control comes by itself, a recording starts from teleop,
and a closed Start recording always says why."""

from __future__ import annotations

from tests.test_web_control import HTML, READY, card
from tests.test_web_static import _run_panel_script

SOCKET = """
    let clock = 1000, answer = { ok: true, status: 200, json: async () => ({ ok: true }) };
    const asked = [], sockets = [];
    globalThis.performance = { now: () => clock };
    globalThis.location = { protocol: "http:", host: "localhost", hash: "" };
    globalThis.WebSocket = class { static OPEN = 1;
      constructor() { this.readyState = 1; sockets.push(this); }
      send() {} close() { this.readyState = 3; this.onclose({ code: 1000 }); } };
    globalThis.fetch = async (url) => { asked.push(url); return answer; };
    view.$refs = {}; view.loadConfig = view.loadDatasets = view.route = () => {};
    let seq = 0;
    const status = async (operator, control_free, more = {}) => {
      sockets.at(-1).onmessage({ data: JSON.stringify({ type: "status", state: "IDLE",
        seq: ++seq, job: {}, operator, control_free, ...more }) });
      for (let i = 0; i < 9; i++) await null;
    };
    const takes = () => asked.filter((u) => u === "/api/session/take").length;
    view.open(); sockets[0].onopen();
"""


def test_free_control_is_taken_once_when_the_page_opens():
    _run_panel_script(
        SOCKET
        + """
    await status(false, true); await status(false, true); await status(true, false);
    assert.equal(takes(), 1);
    """
    )


def test_control_of_another_tab_is_left_alone():
    _run_panel_script(
        SOCKET
        + """
    await status(false, false);
    clock += 60000;
    await status(false, true);
    assert.equal(takes(), 0, "a page that is only watching does not jump in later");
    """
    )


def test_a_reload_waits_a_moment_for_its_old_connection_to_end():
    _run_panel_script(
        SOCKET
        + """
    await status(false, false);
    clock += 1500;
    await status(false, true);
    assert.equal(takes(), 1);
    """
    )


def test_released_or_lost_control_is_not_taken_back():
    _run_panel_script(
        SOCKET
        + """
    await status(false, true); await status(true, false);
    await status(false, true);
    assert.equal(takes(), 1, "after Release control");
    sockets[0].close(); view.open(); sockets[1].onopen();
    await status(false, true);
    assert.equal(takes(), 1, "nor after a new connection of the same page");
    """
    )


def test_control_taken_by_hand_and_released_at_once_stays_free():
    _run_panel_script(
        SOCKET
        + """
    await status(false, false);
    clock += 500; await status(true, false);
    clock += 500; await status(false, true);
    assert.equal(takes(), 0);
    """
    )


def test_a_refused_try_is_silent_and_a_pressed_button_is_not():
    _run_panel_script(
        SOCKET
        + """
    answer = { ok: false, status: 409, json: async () => ({ error: "Another panel has control" }) };
    await status(false, true);
    assert.equal(takes(), 1);
    assert.equal(view.toast || "", "");
    await view.changeControl("take");
    assert(view.toast.includes("Another panel"));
    """
    )


def test_control_is_not_asked_of_an_unresponsive_worker():
    _run_panel_script(
        SOCKET
        + """
    await status(false, true, { worker_stale: true });
    assert.equal(takes(), 0);
    await status(false, true);
    assert.equal(takes(), 1);
    """
    )


FORM = (
    READY
    + """
    const good = { calibration: { follower: { match: true } }, camera: { age_ms: 10 },
      cameras: { front: { ready: true, age_ms: 10 } }, host: { disk_free_gb: 200 } };
    view.form = { dataset: "x", task: "y", episodes: 2, episode_s: 20, countdown_s: 3 };
"""
)


def test_a_recording_starts_from_teleop_and_the_page_says_what_happens():
    _run_panel_script(
        FORM
        + """
    at("TELEOP", good);
    assert.equal(view.recordStartEnabled(), true);
    assert.equal(view.recordNote(),
      "Teleop is on. The arm holds still for a moment, then follows you again.");
    await view.recordStart();
    assert.deepEqual(sent, ["record_start"]);
    at("IDLE", good);
    assert.equal(view.recordNote(), "");
    """
    )


def test_a_refusal_after_teleop_stopped_still_finds_its_field():
    _run_panel_script(
        FORM
        + """
    const field = (message, code = "busy") => view.recordErrorField("record_start",
      { type: "error", code, message: message + ". Teleop was stopped." });
    assert.equal(field("a job or command is working on this dataset"), "dataset");
    assert.equal(field("dataset 'x' already exists", "range"), "dataset");
    assert.equal(field("cannot continue: other cameras", "range"), "dataset");
    """
    )


def test_a_closed_start_button_always_says_why():
    _run_panel_script(
        FORM
        + """
    for (const state of Object.keys(ALLOWED)) {
      if (RECORD_STATES.includes(state)) continue; // the form is not shown
      at(state, good);
      assert(view.recordStartEnabled() || view.recordNote(), state);
    }
    at("PARKING", good); assert.equal(view.recordNote(), "The arm is moving. Wait until it stops.");
    at("POLICY", good);
    assert.equal(view.recordNote(), "A model is driving the arm. Stop it first.");
    at("DISCONNECTED"); assert.equal(view.recordNote(), "Finish the checks above first.");
    at("IDLE", good);
    view.operator = false; assert.equal(view.recordNote(), T.viewOnlyWhy); view.operator = true;
    view.form.task = ""; assert.equal(view.recordNote(), "Check the marked fields.");
    view.form.task = "y";
    view.restSaveConfirming = true; assert(view.recordNote()); view.restSaveConfirming = false;
    view.pendingCommand = "record_start"; assert.equal(view.recordNote(), "Opening the dataset…");
    view.pendingCommand = "park"; assert(view.recordNote()); view.pendingCommand = null;
    at("IDLE", { ...good, worker_stale: true }); assert.equal(view.recordNote(), T.workerOffline);
    """
    )


def test_ready_to_record_is_only_said_when_it_is():
    """It stood over a closed button while a model or a park moved the arm."""
    _run_panel_script(
        FORM
        + """
    for (const [state, title] of [["IDLE", "Ready to record"], ["TELEOP", "Ready to record"],
      ["PARKING", "Checks passed"], ["POLICY", "Checks passed"]]) {
      at(state, good);
      assert.equal(view.checksHeading(), "✔ " + title, state);
      assert.equal(view.checksShown(), false, "the list stays folded: the form does not move");
    }
    at("DISCONNECTED"); assert.equal(view.checksHeading(), "Before you record");
    """
    )


def test_the_note_is_under_the_button():
    """Inside the bar that stays in view: the bar covered the first line when it stood below."""
    assert '<div class="startbar">' in card("session")
    form = card("session").split('x-text="T.recordStart"')[1]
    assert 'role="status"' in form.split("</form>")[0]
    assert 'x-text="recordNote()"' in form.split("</form>")[0]
    assert 'x-text="checksHeading()"' in HTML
