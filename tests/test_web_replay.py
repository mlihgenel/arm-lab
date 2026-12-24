"""Replaying an episode from the panel: chosen on the dataset's page, played where the arm is."""

from __future__ import annotations

import re

from tests import panel_page
from tests.test_web_static import _run_panel_script

HTML = panel_page.html()
READY = """
    globalThis.location = { hash: "" };
    view.operator = view.connected = view.statusReady = true; view.page = "simulation";
    const sent = [], posted = [];
    view.cmd = async (type, args) => { sent.push([type, args]); return { type: "ack" }; };
    let reply = { ok: true, status: 200, json: async () => ({ ok: true }) };
    globalThis.panelFetch = async (url, options) => {
      posted.push([url, options?.body && JSON.parse(options.body)]); return reply; };
    view.loadConfig = () => {};
    const at = (state, replay = {}, job = {}, sim = true) => {
      view.status = { state, sim, job, replay: { id: "abc", dataset: "cube", dataset_id: "d1",
        episode: 1, seconds: 12.4, source: "sim", at_start: false, notes: [], ended: null,
        message: null, ...replay } };
      view.cfg = { sim, mock: false };
      view.observeReplayStep(); };
    const release = () => { for (const t of timers.splice(0)) if (t.ms === MAIN_ACTION_WAIT_MS)
      t.fn(); };
    const step = () => { release(); const s = view.replayStep(); return [s.key, s.enabled]; };
    const set = (more = {}) => ({ id: "d1", name: "cube", episodes: 3, linked: false,
      status: { key: "complete" }, ...more });
"""


def run(body: str) -> None:
    _run_panel_script(READY + body)


def test_the_dataset_page_says_why_an_episode_cannot_be_played():
    run("""
    at("IDLE"); assert.equal(view.replayWhy(set()), "");
    assert.deepEqual(view.replayEpisodes(set()), [1, 2, 3]);
    assert.deepEqual(view.replayEpisodes(set({ episodes: T.none })), []);
    at("IDLE", {}, {}, false); assert.match(view.replayWhy(set()), /real arm/);
    view.cfg = { mock: true }; assert.equal(view.replayWhy(set()), "");
    at("DISCONNECTED"); assert.equal(view.replayWhy(set()), "");
    for (const state of ["REPLAY", "POLICY", "PARKING", "RECORDING", "SAVING"]) {
      at(state); assert.ok(view.replayWhy(set()), state); }
    at("IDLE"); assert.ok(view.replayWhy(set({ status: { key: "incomplete" } })));
    assert.ok(view.replayWhy(set({ episodes: 0 })));
    view.operator = false; assert.equal(view.replayWhy(set()), T.viewOnlyWhy);
    """)


def test_choosing_an_episode_loads_it_and_opens_the_page_of_the_arm():
    run("""
    (async () => {
      at("IDLE"); view.replayEpisode = "2";
      await view.loadReplay(set());
      const body = { dataset: "cube", dataset_id: "d1", episode: 1 };
      assert.deepEqual(posted, [["/api/replay/load", body]]);
      assert.equal(location.hash, "#/simulation"); assert.deepEqual(sent, []);
      location.hash = "here";
      reply = { ok: false, status: 409, json: async () => ({ error: "busy now" }) };
      let said = ""; view.showToast = (text) => { said = text; };
      await view.loadReplay(set());
      assert.equal(location.hash, "here"); assert.match(said, /busy now/);
      at("IDLE", {}, {}, false); posted.length = 0;
      await view.loadReplay(set()); assert.deepEqual(posted, []);
      at("IDLE"); view.replayEpisode = "9"; // of a larger dataset that was open before
      await view.loadReplay(set()); assert.equal(posted[0][1].episode, 0);
    })().catch((e) => { console.error(e); process.exit(1); });
    """)


def test_the_button_is_the_next_step():
    run("""
    at("DISCONNECTED"); assert.deepEqual(step(), ["connect", true]);
    at("CONNECTING"); assert.deepEqual(step(), ["connecting", false]);
    at("IDLE"); assert.deepEqual(step(), ["home", true]);
    at("PARKING", {}, { phase: "to_start" }); assert.deepEqual(step(), ["moving", false]);
    at("IDLE", { at_start: true }); assert.deepEqual(step(), ["start", true]);
    at("REPLAY", {}, { phase: "placing" }); assert.deepEqual(step(), ["placing", false]);
    at("REPLAY", {}, { phase: "playing" }); assert.deepEqual(step(), ["playing", false]);
    assert.equal(view.stopEnabled(), true);
    for (const state of ["ESTOP", "TELEOP", "RECORDING"]) {
      at(state); step(); assert.equal(view.replayStep().enabled, false);
      assert.ok(view.replayStep().why, state); }
    view.operator = false; at("IDLE"); step(); assert.equal(view.replayStep().enabled, false);
    """)


def test_a_click_is_sent_once_and_names_the_episode():
    run("""
    (async () => {
      at("IDLE"); release();
      await view.replayNext({ detail: 1 }); await view.replayNext({ detail: 2 });
      assert.deepEqual(sent, [["replay_home", { replay: "abc" }]]);
      at("IDLE", { at_start: true });
      await view.replayNext({ detail: 1 }); // meant for the step before
      assert.equal(sent.length, 1);
      release(); await view.replayNext({ detail: 1 });
      assert.deepEqual(sent[1], ["replay_start", { replay: "abc" }]);
      at("DISCONNECTED"); release(); await view.replayNext({ detail: 1 });
      assert.equal(sent[2][0], "connect");
    })().catch((e) => { console.error(e); process.exit(1); });
    """)


def test_what_differs_how_far_it_is_and_how_it_ended_are_said():
    run("""
    at("IDLE", { notes: ["scene", "gripper", "cube"] });
    assert.equal(view.replayNotes().length, 3); assert.ok(view.replayNotes().every(Boolean));
    at("IDLE", { source: "real", notes: ["no_objects"] });
    assert.match(view.replayNotes()[0], /only the arm moves/i);
    assert.match(view.replayTitle(), /cube.*episode 2/i);
    assert.equal(view.replayTime(), null);
    at("REPLAY", {}, { phase: "playing", elapsed_s: 3.1, duration_s: 12.4 });
    assert.equal(view.replayTime().share, 0.25); assert.match(view.replayTime().text, /3 of 12 s/);
    assert.equal(view.replayEnded(), "");
    for (const ended of ["time", "stop", "estop"]) { at("IDLE", { ended });
      assert.ok(view.replayEnded(), ended); }
    at("IDLE", { ended: "problem", message: "The panel was closed." });
    assert.equal(view.replayEnded(), "The panel was closed.");
    at("ERROR", { ended: "problem" }); assert.ok(view.replayEnded());
    """)


def test_a_replay_is_known_everywhere_as_the_arm_moving_by_itself():
    run("""
    at("REPLAY"); assert.ok(MOVING_STATES.includes("REPLAY"));
    assert.ok(T.recordBusy.REPLAY); assert.equal(view.runLocked(), true);
    view.routed = false; view.page = "datasets";
    view.followRecording("REPLAY"); assert.equal(location.hash, "#/simulation");
    """)


def test_every_control_has_a_name_and_the_reason_is_tied_to_it():
    control = HTML[HTML.index('<section class="panel control" x-show="driving()">') :]
    control = control[: control.index("</section>")]
    assert control.index('@click="stop()"') < control.index('class="replay"')  # one Stop for all
    card = control[control.index('class="replay"') : control.index('class="ports"')]
    assert 'x-show="status.replay?.id"' in card
    assert 'aria-describedby="replay-why"' in card and 'id="replay-why"' in card
    assert "replayTime()" in card and "replayNotes()" in card
    form = HTML[HTML.index('class="panel replay-choice"') :]
    form = form[: form.index("</section>")]
    assert 'for="replay-episode"' in form and 'id="replay-episode"' in form
    assert 'aria-describedby="replay-choice-why"' in form and 'id="replay-choice-why"' in form
    assert not re.search(r">[^<>\s][^<>]*<", card + form)  # every text comes from strings.js


def test_the_note_says_whether_the_objects_are_in_the_simulation():
    run("""
    const note = (sim, bySource = null) => view.replayNote({ sim, bySource });
    assert.equal(note(true), T.replay.simNote);
    assert.equal(note(false, { real: 2, sim: 1 }), T.replay.mixedNote);
    assert.equal(note(false, { real: 2, mock: 1 }), T.replay.realNote);
    assert.equal(note(false), T.replay.realNote);
    """)
