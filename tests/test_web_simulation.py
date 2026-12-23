"""The Simulation page: the simulated arm has its own page, Control is for the real arm."""

from __future__ import annotations

from tests import panel_page
from tests.test_web_static import _run_panel_script

HTML = panel_page.html()

SETUP = """
  globalThis.location = { hash: "" };
  view.connected = view.statusReady = view.operator = true;
  const sent = []; let reply = { ok: true, status: 200, json: async () => ({ ok: true }) };
  globalThis.panelFetch = async (url, options) => {
    sent.push([url, options?.body]);
    return reply;
  };
  view.loadConfig = () => {};
  const mode = (sim, state = "DISCONNECTED") => {
    view.status = { mode: "run", generation: 1, state, sim, camera: { preview: "normal" } };
    view.cfg = { mode: "run", generation: 1, sim, sim_switch_available: true, sim_switch: null };
  };
  const shown = (page) => {
    view.page = page;
    return [view.driving(), view.cameraShown(), view.armShown()];
  };
"""


def test_the_mode_decides_which_page_drives_and_shows_the_pictures():
    _run_panel_script(
        SETUP
        + """
      mode(false);
      assert.deepEqual(shown("control"), [true, true, true]);
      assert.deepEqual(shown("simulation"), [false, false, false]);
      mode(true);
      assert.deepEqual(shown("control"), [false, false, false]);
      assert.deepEqual(shown("simulation"), [true, true, false]);
      for (const sim of [false, true]) {
        mode(sim);
        assert.deepEqual(shown("record"), [false, true, !sim]);
        assert.deepEqual(shown("datasets"), [false, false, false]);
      }
    """
    )


def test_no_stream_runs_behind_a_card_that_does_not_show_it():
    _run_panel_script(
        SETUP
        + """
      view.cameraReachable = () => true;
      mode(true, "IDLE");
      view.page = "control"; assert.equal(view.camWanted(), false);
      view.page = "simulation"; assert.equal(view.camWanted(), true);
      mode(false, "IDLE"); assert.equal(view.camWanted(), false);
    """
    )


def test_a_panel_opened_with_the_simulation_on_goes_to_its_page_once():
    _run_panel_script(
        SETUP
        + """
      mode(true); view.page = "control"; view.routed = false; location.hash = "#/control";
      view.followRecording("DISCONNECTED");
      assert.equal(location.hash, "#/simulation");
      location.hash = "#/control"; view.followRecording("DISCONNECTED");
      assert.equal(location.hash, "#/control", "later the user may stay on Control");
      mode(false); view.routed = false; view.followRecording("DISCONNECTED");
      assert.equal(location.hash, "#/control");
      mode(true); view.page = "datasets"; view.routed = false; location.hash = "#/datasets";
      view.followRecording("DISCONNECTED");
      assert.equal(location.hash, "#/datasets", "only the default page is replaced");
      assert.deepEqual(sent, [], "opening a page switches nothing");
    """
    )


def test_going_back_to_the_real_arm_opens_control():
    _run_panel_script(
        SETUP
        + """
      mode(true); view.page = "simulation"; location.hash = "#/simulation";
      await view.switchSim(false);
      assert.deepEqual(sent, [["/api/sim", '{"sim":false}']]);
      assert.equal(location.hash, "#/control");
      mode(false); view.page = "simulation"; location.hash = "#/simulation";
      await view.switchSim(true);
      assert.equal(location.hash, "#/simulation");
      // refused: stay, say why
      mode(true); view.page = "simulation"; location.hash = "#/simulation";
      const refusal = { ok: false, error: "MuJoCo is missing" };
      reply = { ok: false, status: 409, json: async () => refusal };
      await view.switchSim(false);
      assert.equal(location.hash, "#/simulation");
      assert.equal(view.toast, "MuJoCo is missing");
      // connected, or only watching: no request at all
      sent.length = 0; mode(true, "TELEOP"); await view.switchSim(false);
      mode(true); view.operator = false; await view.switchSim(false);
      assert.deepEqual(sent, []);
    """
    )


def test_cards_exist_once_and_the_switch_left_control():
    for once in ('x-ref="cam"', 'id="view3d"', "data-connect", 'class="panel joints"'):
        assert HTML.count(once) == 1, once
    assert "sim-switch" not in HTML
    start = HTML.split('class="panel simstart"')[1].split("</section>")[0]
    note = HTML.split('class="panel simnote"')[1].split("</section>")[0]
    control = HTML.split('class="panel control"')[1].split("</section>")[0]
    assert "page === 'simulation' && !isSimMode()" in start and "switchSim(true)" in start
    assert "page === 'control' && isSimMode()" in note and 'href="#/simulation"' in note
    for part in (note, control):
        assert "switchSim(false)" in part and "simSwitchShown()" in part
    for part in (start, note, control):
        assert ':disabled="!simSwitchEnabled()"' in part and "simSwitchReason()" in part
