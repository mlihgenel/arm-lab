"""The Control and Record pages: the main button, the checklist and what a recording left."""

from __future__ import annotations

import re

from tests import panel_page
from tests.test_web_static import STATIC, _run_panel_script

HTML = panel_page.html()
READY = """
    view.operator = true; view.connected = true;
    const sent = [];
    view.cmd = async (type, args) => { sent.push(type); return { type: "ack" }; };
    const at = (state, more = {}) => { view.status = { state, ...more };
      view.observeMainAction(); };
    const release = () => { for (const t of timers.splice(0)) if (t.ms === MAIN_ACTION_WAIT_MS)
      t.fn(); };
"""


def card(name: str) -> str:
    return HTML.split(f'<section class="panel {name}"')[1].split("</section>")[0]


def test_main_action_for_every_state():
    _run_panel_script(
        READY
        + """
    const want = {
      DISCONNECTED: ["connect", "Connect", true], CONNECTING: [null, "Connecting…", false],
      IDLE: ["teleop_start", "Start teleop", true], TELEOP: [null, "Teleop running", false],
      RECORDING: [null, "Go to recording", true], RESETTING: [null, "Go to recording", true],
      SAVING: [null, "Go to recording", true], PARKING: [null, "Parking…", false],
      REPLAY: [null, "Replay running", false], ERROR: ["connect", "Connect", true],
      ESTOP: [null, "Start teleop", false],
    };
    assert.deepEqual(Object.keys(want).sort(), Object.keys(ALLOWED).sort());
    for (const [state, [command, label, enabled]] of Object.entries(want)) {
      at(state); release();
      const a = view.mainAction();
      assert.deepEqual([a.command, a.label, a.enabled], [command, label, enabled], state);
      assert.equal(a.href, RECORD_STATES.includes(state) ? "#/record" : null, state);
    }
    at("ESTOP");
    assert.equal(view.mainAction().note, "Unlock first.");
    """
    )


def test_double_click_on_connect_never_starts_teleop():
    _run_panel_script(
        READY
        + """
    at("DISCONNECTED");
    view.runMainAction({ detail: 1 });
    at("IDLE");                         // the agent was quick
    view.runMainAction({ detail: 2 });
    release();
    view.runMainAction({ detail: 2 });  // the second click of a double click, however late
    assert.deepEqual(sent, ["connect"]);
    view.runMainAction({ detail: 1 });
    assert.deepEqual(sent, ["connect", "teleop_start"]);
    """
    )


def test_main_action_waits_after_its_label_changed():
    _run_panel_script(
        READY
        + """
    at("DISCONNECTED");
    assert.equal(view.mainAction().enabled, true, "nothing to wait for on the first status");
    at("IDLE");
    assert.equal(view.mainAction().enabled, false);
    view.runMainAction({ detail: 0 });  // Enter
    assert.deepEqual(sent, []);
    assert.equal(timers.map((t) => t.ms).join(), "800");
    at("IDLE", { hz: 10 });
    assert.equal(timers.length, 1, "the same label starts no second wait");
    release();
    assert.equal(view.mainAction().enabled, true);
    view.runMainAction({ detail: 0 });
    assert.deepEqual(sent, ["teleop_start"]);
    """
    )


def test_an_older_wait_does_not_end_a_newer_one():
    _run_panel_script(
        READY
        + """
    at("DISCONNECTED"); at("CONNECTING"); at("IDLE");
    timers[0].fn();
    assert.equal(view.mainAction().enabled, false);
    timers[1].fn();
    assert.equal(view.mainAction().enabled, true);
    """
    )


def test_viewer_cannot_use_the_main_action():
    _run_panel_script(
        READY
        + """
    view.operator = false;
    for (const state of ["DISCONNECTED", "IDLE", "ERROR"]) {
      at(state); release();
      assert.equal(view.mainAction().enabled, false, state);
      view.runMainAction({ detail: 1 });
    }
    assert.deepEqual(sent, []);
    at("RECORDING");
    assert.equal(view.mainAction().enabled, true, "a link to the recording is for everyone");
    """
    )


def test_stop_button_is_separate_and_always_present():
    control = card("control")
    stop = re.search(r"<button class=\"btn stop[^>]*>", control)[0]
    assert '@click="stop()"' in stop and "x-show" not in stop
    assert ':disabled="!stopEnabled()"' in stop
    assert control.index("runMainAction($event)") < control.index(stop)
    assert "data-connect" in control, "the focus goes there after the setup"


def test_control_has_no_workflow_steps():
    scripts = "".join(p.read_text(encoding="utf-8") for p in (STATIC / "js").glob("*.js"))
    assert "flowSteps" not in HTML + scripts
    assert 'class="setup-steps"' in HTML.split('class="setup-overlay"')[1], "the setup keeps its steps"
    assert 'class="setup-steps"' not in HTML.split('class="setup-overlay"')[0]


def test_card_is_named_arm_controls():
    assert 'x-text="T.armControls"' in card("control")


def test_camera_and_arm_exist_once():
    assert HTML.count('x-ref="cam"') == 1 and HTML.count('id="view3d"') == 1


def test_telemetry_ids_are_all_in_the_page():
    js = (STATIC / "js/telemetry.js").read_text(encoding="utf-8")
    ids = re.findall(r'(?:setText|setStyle|setAttr|changedElement)\([`"]([^`"]+)[`"]', js)
    names = {name.split("${")[0] for name in ids}
    assert len(names) > 8
    assert {n for n in names if f'id="{n}' not in HTML and f'id="`{n}' not in HTML} == set()


def test_preview_menu_keeps_rate_width_and_snapshot():
    camera = card("camera")
    menu = camera.split("<details")[1].split("</details>")[0]
    for part in ("setPreview(c)", "setPreviewWidth(w)", "previewText()", "cpuText()"):
        assert part in menu
    assert "T.previewNote" in menu, "that it does not change the recording is said, not hinted"
    assert "openSnapshot()" in camera


def test_health_says_high_and_low_with_the_configured_limits():
    _run_panel_script(
        """
    view.statusReady = true;
    view.cfg = { temperature_c: { warn: 50, stop: 60 },
      voltage_v: { follower: { warn: 11, stop: 10 }, leader: { warn: 5, stop: 4.5 } } };
    view.status = { voltage_v: { follower: 10.5, leader: 4.4 },
      temp_c: { follower: { a: 40, b: 61 }, leader: { a: 51 } } };
    const [f, l] = view.healthRows();
    assert.deepEqual([f.voltLevel, f.voltWord, f.hotLevel, f.hotWord], ["warn", "Low", "stop",
      "Too high"]);
    assert.deepEqual([l.voltLevel, l.voltWord, l.hotLevel, l.hotWord], ["stop", "Too low",
      "warn", "High"]);
    view.status = { voltage_v: { follower: 12 }, temp_c: { follower: { a: 30 } } };
    const [ok, none] = view.healthRows();
    assert.deepEqual([ok.voltWord, ok.hotWord, none.voltWord, none.hotWord], ["", "", "", ""]);
    """
    )


def test_every_failed_check_offers_its_fix():
    _run_panel_script(
        READY
        + """
    view.cfg = { cameras: { front: { width: 640, height: 480 } }, loop: { record_hz: 30 } };
    const find = (key) => view.preflight().find((c) => c.key === key);
    at("DISCONNECTED");
    assert.deepEqual(view.preflight().map((c) => c.key), ["arms", "calibration", "camera",
      "disk", "rest"]);
    assert.equal(find("arms").fix.label, "Connect");
    assert.equal(find("calibration").fix, null);
    assert.equal(find("calibration").waits, true,
      "nothing is wrong yet: it is known after Connect");
    assert.equal(find("camera").waits, true);
    view.runFix(find("arms"), { detail: 1 });
    view.runFix(find("arms"), { detail: 2 });
    assert.deepEqual(sent, ["connect"]);
    at("IDLE", { calibration: { follower: { match: false } }, camera: { problem: "lost" },
      cameras: { front: { problem: "lost", ready: false } }, host: { disk_free_gb: 1 } });
    assert.equal(find("arms").fix, null);
    assert.equal(find("calibration").fix.href, "#/diagnostics/arms");
    assert.equal(find("camera").fix.label, "Reconnect camera");
    assert.equal(find("disk").fix.href, "#/datasets");
    assert.equal(find("rest").fix.label, "Save rest pose");
    view.runFix(find("camera"), { detail: 1 });
    assert.deepEqual(sent, ["connect", "camera_reconnect"]);
    view.runFix(find("rest"), { detail: 1 });
    assert.equal(view.restSaveConfirming, true, "it still asks");
    """
    )


def test_drawing_the_checklist_never_runs_a_fix():
    """Alpine calls whatever function an expression gives: x-show="c.fix?.run" connected the arms
    as soon as the page was drawn. So a check carries names, never functions."""
    _run_panel_script(
        READY
        + """
    at("DISCONNECTED");
    const walk = (value, path) => {
      assert.notEqual(typeof value, "function", path);
      if (value && typeof value === "object") for (const [k, v] of Object.entries(value)) walk(v,
        path + "." + k);
    };
    for (const state of Object.keys(ALLOWED)) { at(state); walk(view.preflight(), state);
      walk(view.mainAction(), state); }
    assert.deepEqual(sent, []);
    """
    )
    shown = " ".join(re.findall(r'\s(?:x-(?:show|text|if|model)|:[\w-]+)="([^"]*)"', HTML))
    for name in (
        "runFix",
        "runMainAction",
        "cmd",
        "park",
        "restGo",
        "askRestSave",
        "confirmRestSave",
    ):
        assert not re.search(rf"(?<![.'])\b{name}\b(?!')", shown), (
            f"{name} in an expression that only shows something"
        )


def test_fix_buttons_are_closed_for_a_viewer():
    _run_panel_script(
        READY
        + """
    view.operator = false;
    at("DISCONNECTED");
    const arms = view.preflight()[0];
    assert.equal(arms.fix.enabled, false);
    view.runFix(arms, { detail: 1 });
    assert.deepEqual(sent, []);
    """
    )


def test_connect_from_record_stays_on_record():
    session = card("session")
    assert "#/control" not in session
    assert 'data-confirm="rest-save"' in session, "its question is on this page too"


def test_a_finished_checklist_folds():
    _run_panel_script(
        READY
        + """
    view.form = { dataset: "x", episode_s: 20 };
    const good = { calibration: { follower: { match: true } }, camera: { age_ms: 10 },
      cameras: { front: { ready: true, age_ms: 10 } }, host: { disk_free_gb: 200 } };
    at("IDLE", good);
    assert.equal(view.preflightReady(), true, "the rest pose is optional");
    assert.equal(view.checksShown(), false);
    view.checksOpen = true;
    assert.equal(view.checksShown(), true);
    view.checksOpen = false;
    at("IDLE", { ...good, cameras: { front: { ready: false } } });
    assert.equal(view.checksShown(), true);
    at("IDLE", good);
    view.recordError = (command, field) => (field === "disk" ? "not enough" : "");
    assert.equal(view.checksShown(), true, "what the agent refused is not folded away");
    """
    )


def test_recording_hides_the_form_and_keeps_camera_and_arm():
    assert "'is-recording': page === 'record' && recordingActive()" in HTML
    for name in ("camera", "arm"):
        assert "x-show=\"page === 'control' || page === 'record'\"" in card(name).split(">")[0]


def test_recording_ids_are_in_the_page():
    for name in ("rec-cd", "rec-time", "rec-fill", "rec-save"):
        assert HTML.count(f'id="{name}"') == 1


RESULT = (
    READY
    + """
    const list = (...rows) => { view.loadDatasets = async () => { view.datasets = rows; }; };
    const row = (name, episodes, more = {}) => ({ dataset_id: "d1", name, episodes,
      root_kind: "write",
      recording_status: "complete", ...more });
    const end = async (after, was = "SAVING", dataset = "cubes") => {
      view.status = after;
      await view.observeRecordingEnd({ state: was, dataset }, view.loadDatasets());
    };
"""
)


def test_result_counts_what_the_dataset_holds():
    _run_panel_script(
        RESULT
        + """
    list(row("cubes", 10), row("other", 3));
    await end({ state: "IDLE", job: null });
    assert.deepEqual([view.recordResult.name, view.recordResult.id], ["cubes", "d1"]);
    assert.equal(view.recordResult.text, "10 episodes in this dataset.");
    list(row("cubes", 1));
    await end({ state: "IDLE", job: null });
    assert.equal(view.recordResult.text, "1 episode in this dataset.");
    """
    )


def test_discarded_only_recording_says_nothing_was_saved():
    _run_panel_script(
        RESULT
        + """
    list(row("other", 3));
    await end({ state: "IDLE", job: null });
    assert.deepEqual([view.recordResult.id, view.recordResult.text], [null, "Nothing was saved."]);
    """
    )


def test_result_is_not_shown_after_estop_or_an_unread_list():
    _run_panel_script(
        RESULT
        + """
    list(row("cubes", 2));
    for (const state of ["ESTOP", "ERROR", "DISCONNECTED"]) {
      await end({ state, job: null });
      assert.equal(view.recordResult, null, state);
    }
    view.loadDatasets = async () => { view.datasetsError = true; };
    await end({ state: "IDLE", job: null });
    assert.equal(view.recordResult, null, "it does not guess");
    """
    )


def test_an_estop_while_the_list_is_read_shows_no_result():
    _run_panel_script(
        RESULT
        + """
    list(row("cubes", 2));
    view.status = { state: "IDLE", job: null };
    const waiting = view.observeRecordingEnd({ state: "SAVING", dataset: "cubes" },
      view.loadDatasets());
    view.status = { state: "ESTOP", job: null };
    await waiting;
    assert.equal(view.recordResult, null);
    """
    )


def test_reload_during_recording_shows_no_result():
    _run_panel_script(
        RESULT
        + """
    list(row("cubes", 2));
    await end({ state: "RECORDING", job: { dataset: "cubes" } }, undefined, undefined);
    await end({ state: "IDLE", job: null }, "IDLE", undefined);
    assert.equal(view.recordResult, null);
    """
    )


def test_a_new_recording_gets_a_free_name():
    _run_panel_script(
        RESULT
        + """
    const day = defaultDatasetName();
    view.datasets = [row(day, 1), row(day + "_2", 1)];
    view.recordResult = { id: "d1", name: day, text: "" };
    view.form = { ...view.form, dataset: day, append: true, dataset_id: "d1" };
    view.newRecording();
    assert.deepEqual([view.form.dataset, view.form.append, view.recordResult], [day + "_3",
      false, null]);
    assert.equal(view.formErrors().dataset, "");
    """
    )


def test_existing_name_offers_to_add():
    _run_panel_script(
        RESULT
        + """
    globalThis.location = { hash: "" };
    view.datasets = [row("cubes", 4, { task: "Pick" })];
    view.form = { ...view.form, dataset: "cubes", append: false };
    assert.equal(view.appendableRow().id, "d1");
    view.continueRecording(view.appendableRow());
    assert.deepEqual([view.form.append, view.form.dataset_id, view.form.task], [true, "d1",
      "Pick"]);
    assert.equal(view.appendableRow(), null, "it is already adding");
    view.form = { ...view.form, dataset: "new_one", append: false };
    assert.equal(view.appendableRow(), null);
    """
    )


def test_imported_dataset_does_not_offer_to_add():
    _run_panel_script(
        RESULT
        + """
    view.datasets = [row("cubes", 4, { imported: { source: "hub" } })];
    view.form = { ...view.form, dataset: "cubes", append: false };
    assert.equal(view.appendableRow(), null);
    """
    )


def test_the_form_says_how_long_the_recording_is():
    _run_panel_script(
        RESULT
        + """
    view.form = { ...view.form, episodes: 6, episode_s: 20 };
    assert.equal(view.recordEstimate(), "About 2 min of recording.");
    view.form = { ...view.form, episodes: 1 };
    assert.equal(view.recordEstimate(), "Less than a minute of recording.");
    view.form = { ...view.form, episodes: "" };
    assert.equal(view.recordEstimate(), "");
    """
    )


def test_the_checklist_is_not_ready_during_an_emergency_stop():
    _run_panel_script(
        READY
        + """
    view.form = { dataset: "x", episode_s: 20 };
    at("ESTOP", { calibration: { follower: { match: true } }, camera: { age_ms: 10 },
      cameras: { front: { ready: true, age_ms: 10 } }, host: { disk_free_gb: 200 } });
    assert.equal(view.preflightReady(), false);
    const unlock = view.preflight()[0];
    assert.equal(unlock.fix.label, "Unlock");
    view.runFix(unlock, { detail: 1 });
    assert.deepEqual(sent, ["estop_reset"]);
    """
    )


def test_the_name_just_recorded_is_not_an_error():
    _run_panel_script(
        RESULT
        + """
    list(row("cubes", 2));
    view.form = { ...view.form, dataset: "cubes", append: false };
    await end({ state: "IDLE", job: null });
    assert.deepEqual([view.nameError(), view.nameHint()],
      ["", "Just recorded. Choose Record more or New recording above."]);
    assert.equal(view.recordStartEnabled(), false, "it still cannot start under this name");
    view.recordResult = null;
    assert.equal(view.nameError(), "A dataset with this name already exists");
    """
    )


def test_the_first_wait_does_not_end_the_wait_of_the_same_label_later():
    _run_panel_script(
        READY
        + """
    at("DISCONNECTED"); at("IDLE"); at("PARKING"); at("IDLE");
    timers[0].fn();
    view.runMainAction({ detail: 1 });
    assert.equal(sent.length, 0);
    timers[2].fn();
    view.runMainAction({ detail: 1 });
    assert.equal(sent.join(), "teleop_start");
    """
    )


def test_an_open_rest_pose_question_blocks_the_start_and_ends_with_it():
    """Hidden but open, it swallowed Enter and the first Esc of the recording."""
    _run_panel_script(
        READY
        + """
    at("IDLE");
    view.form = { ...view.form, dataset: "x", task: "y" };
    assert.equal(view.recordStartEnabled(), true);
    view.askRestSave();
    assert.equal(view.recordStartEnabled(), false);
    view.dropStaleRestQuestion();
    assert.equal(view.restSaveConfirming, true);
    at("RESETTING");
    view.dropStaleRestQuestion();
    assert.equal(view.restSaveConfirming, false);
    """
    )
    net = (STATIC / "js/net.js").read_text(encoding="utf-8")
    assert "this.dropStaleRestQuestion();" in net


def test_a_late_list_of_an_older_recording_changes_nothing():
    _run_panel_script(
        RESULT
        + """
    const answers = [];
    view.loadDatasets = () => {
      view.datasetsRequest += 1;
      return new Promise((ok) => answers.push(ok));
    };
    view.status = { state: "IDLE", job: null };
    view.datasets = [row("a", 1), row("b", 2, { dataset_id: "d2" })];
    const first = view.observeRecordingEnd({ state: "SAVING", dataset: "a" }, view.loadDatasets());
    const second = view.observeRecordingEnd({ state: "SAVING", dataset: "b" }, view.loadDatasets());
    answers[1](); await second;
    assert.equal(view.recordResult.name, "b");
    answers[0](); for (let i = 0; i < 9; i++) await null; answers[2]?.(); await first;
    assert.equal(view.recordResult.name, "b");
    """
    )


def test_an_imported_dataset_can_still_lose_episodes():
    _run_panel_script(
        RESULT
        + """
    view.datasets = [row("cubes", 4, { imported: { source: "hub" } })];
    assert.equal(view.datasetRows()[0].canContinue, false);
    assert.equal(view.datasetRows()[0].canEdit, true);
    """
    )
    assert 'x-show="operator && selectedDataset().canEdit"' in HTML


def test_old_readings_are_not_ready_to_record():
    _run_panel_script(
        READY
        + """
    view.form = { dataset: "x", episode_s: 20 };
    const good = { calibration: { follower: { match: true } }, camera: { age_ms: 10 },
      cameras: { front: { ready: true, age_ms: 10 } }, host: { disk_free_gb: 200 } };
    at("IDLE", good);
    assert.equal(view.preflightReady(), true);
    at("IDLE", { ...good, worker_stale: true });
    assert.equal(view.preflightReady(), false);
    at("IDLE", good);
    view.statusReady = false;
    assert.equal(view.preflightReady(), false);
    """
    )
