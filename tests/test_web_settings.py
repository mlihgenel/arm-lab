"""Panel Settings page tests (sections, validation, conflicts, trash and limit confirmation)."""

from __future__ import annotations

from armlab.web import page as panel_page
from tests.test_web_static import _run_panel_script

_SAMPLE = """
const sampleSettings = (more = {}) => ({
  ok: true,
  device: {
    editable: true,
    reason: null,
    path: "/data/config/devices/bench.yaml",
    revision: "rev-dev-1",
    teleop_hz: 60,
    vcodec: "libsvtav1",
    values: {
      "preview.fps": 15,
      "preview.width": 640,
      "preview.quality": 70,
      "preview.during_recording": "low",
      "loop.record_hz": 30,
      "record.streaming_encode": false,
      "datasets.write_root": "/data/datasets",
      "datasets.read_roots": ["/data/old"],
    },
    ...(more.device || {}),
  },
  storage: {
    root: "/data/datasets",
    free_bytes: 200_000_000_000,
    trash: [
      { entry: "pick-20261222-120000", name: "pick", deleted_at: "2026-12-22T12:00:00",
        bytes: 1024 },
      { entry: "drop-20261222-120500", name: "drop", deleted_at: "2026-12-22T12:05:00",
        bytes: 2048 },
    ],
    ...(more.storage || {}),
  },
  training: {
    max_job_usd: "10.00",
    revision: "rev-train-1",
    error: null,
    ...(more.training || {}),
  },
  targets: [{ name: "gpu", ssh: "me@gpu.local" }],
  safety: {
    estop_mode: "torque_off",
    temperature_c: { warn: 65, stop: 70 },
    voltage_v: { follower: { warn: 11.0, stop: 10.5 }, leader: { warn: 4.6, stop: 4.3 } },
  },
});
"""


def test_settings_sections_and_old_link():
    _run_panel_script(
        _SAMPLE
        + """
    globalThis.location = { hash: "#/settings" };
    globalThis.history = { replaceState() {} };
    view.$refs = {};
    globalThis.fetch = async (url) => {
      if (url === "/api/settings") return { ok: true, json: async () => sampleSettings() };
      return { ok: true, json: async () => ({}) };
    };
    view.route();
    assert.equal(view.page, "settings");
    assert.equal(view.settingsTab, "general");
    const tabs = [
      "general", "device", "recording", "storage", "hub", "training", "targets", "safety",
    ];
    for (const tab of tabs) {
      location.hash = "#/settings/" + tab;
      view.route();
      assert.equal(view.settingsTab, tab);
    }
    location.hash = "#/settings/unknown";
    view.route();
    assert.equal(view.settingsTab, "general");
    """
    )


def test_viewer_sees_but_cannot_save():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = false;
    view.connected = true;
    view.status = { state: "DISCONNECTED" };
    globalThis.fetch = async () => ({ ok: true, json: async () => sampleSettings() });
    await view.loadSettings();
    view.settingsDraft["preview.fps"] = 30;
    view.settingsDraft.max_job_usd = "5";
    assert.equal(view.settingsCanSave("recording"), false);
    assert.equal(view.settingsSaveWhy("recording"), T.viewOnlyWhy);
    assert.equal(view.settingsCanSave("training"), false);
    assert.equal(view.settingsSaveWhy("training"), T.viewOnlyWhy);
    """
    )


def test_record_rates_divide_the_teleop_rate():
    _run_panel_script(
        _SAMPLE
        + """
    globalThis.fetch = async () => ({ ok: true, json: async () => sampleSettings() });
    await view.loadSettings();
    const rates60 = view.recordRateOptions();
    assert.ok(rates60.length > 0);
    assert.ok(rates60.every((r) => Number.isInteger(r) && r > 0 && 60 % r === 0));
    assert.ok(rates60.includes(30) && rates60.includes(60));
    view.settingsData.device.teleop_hz = 50;
    const rates50 = view.recordRateOptions();
    assert.ok(rates50.every((r) => Number.isInteger(r) && r > 0 && 50 % r === 0));
    assert.ok(!rates50.includes(30));
    """
    )


def test_changing_the_folder_keeps_the_old_one_listed():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    view.connected = true;
    view.status = { state: "DISCONNECTED" };
    const sent = [];
    globalThis.fetch = async (url, opts) => {
      if (opts?.body) sent.push([url, JSON.parse(opts.body)]);
      if (url === "/api/settings") return { ok: true, json: async () => sampleSettings() };
      return {
        ok: true,
        json: async () => ({ ok: true, backup: "bench.bak", changed: ["datasets.write_root"] }),
      };
    };
    await view.loadSettings();
    view.settingsDraft["datasets.write_root"] = "/data/new_datasets";
    assert.equal(view.settingsKeepOldRoot, true);
    await view.saveDeviceSettings("storage");
    const call = sent.find(([u]) => u === "/api/settings/device");
    assert.ok(call);
    assert.equal(call[1].changes["datasets.write_root"], "/data/new_datasets");
    assert.ok(call[1].changes["datasets.read_roots"].includes("/data/datasets"));
    assert.ok(call[1].changes["datasets.read_roots"].includes("/data/old"));
    """
    )


def test_save_says_why_it_is_closed():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    view.connected = true;
    view.status = { state: "IDLE" };
    globalThis.fetch = async () => ({ ok: true, json: async () => sampleSettings() });
    await view.loadSettings();
    view.settingsDraft["preview.fps"] = 10;
    assert.equal(view.settingsCanSave("recording"), false);
    assert.ok(view.settingsSaveWhy("recording").toLowerCase().includes("disconnect"));
    view.status = { state: "DISCONNECTED" };
    view.jobs = [{ id: "j1", state: "running" }];
    assert.equal(view.settingsCanSave("recording"), false);
    assert.ok(view.settingsSaveWhy("recording").length > 0);
    view.jobs = [];
    assert.equal(view.settingsCanSave("recording"), true);
    assert.equal(view.settingsSaveWhy("recording"), "");
    // Built-in device is not editable and explains why.
    view.settingsData.device.editable = false;
    view.settingsData.device.reason = "The built-in demo cannot be edited.";
    assert.equal(view.settingsCanSave("recording"), false);
    assert.equal(view.settingsSaveWhy("recording"), "The built-in demo cannot be edited.");
    """
    )


def test_a_changed_file_keeps_what_was_typed():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    view.connected = true;
    view.status = { state: "DISCONNECTED" };
    globalThis.fetch = async (url) => {
      if (url === "/api/settings") return { ok: true, json: async () => sampleSettings() };
      return {
        ok: false, status: 409,
        json: async () => ({ ok: false, error: "The file changed. Reload settings." }),
      };
    };
    await view.loadSettings();
    view.settingsDraft["preview.fps"] = 25;
    await view.saveDeviceSettings("recording");
    assert.equal(view.settingsConflict, true);
    assert.ok(view.settingsError.includes("changed"));
    assert.equal(view.settingsDraft["preview.fps"], 25);
    """
    )


def test_trash_sends_the_list_that_was_confirmed():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    const sent = [];
    let current = sampleSettings();
    globalThis.fetch = async (url, opts) => {
      if (opts?.body) sent.push([url, JSON.parse(opts.body)]);
      if (url === "/api/settings") return { ok: true, json: async () => current };
      return { ok: true, json: async () => ({ ok: true, deleted: 2 }) };
    };
    await view.loadSettings();
    view.askEmptyTrash();
    assert.deepEqual(JSON.parse(JSON.stringify(view.trashEmptyAsk)), [
      "pick-20261222-120000", "drop-20261222-120500",
    ]);
    assert.equal(view.confirmKey(), "trash-empty");
    // If the trash list changes while the confirm box is open, the confirm closes.
    current = sampleSettings({ storage: { free_bytes: 100, trash: [
      { entry: "new-20261222-130000", name: "new", deleted_at: "2026-12-22T13:00:00", bytes: 512 },
    ] } });
    await view.loadSettings();
    assert.equal(view.trashEmptyAsk, null);
    // Open again and confirm: sends the exact entries that were shown, and their folder, also
    // when another one with an entry of the same name came into use meanwhile.
    view.askEmptyTrash();
    view.settingsData.storage.root = "/other";
    await view.confirmEmptyTrash();
    const call = sent.find(([u]) => u === "/api/trash/empty");
    assert.deepEqual(JSON.parse(JSON.stringify(call[1])), {
      entries: ["new-20261222-130000"], root: "/data/datasets",
    });
    await view.restoreTrashEntry("new-20261222-130000");
    assert.equal(sent.find(([u]) => u === "/api/trash/restore")[1].root, "/other"); // as shown now
    """
    )


def test_higher_limit_needs_its_own_yes():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    const sent = [];
    globalThis.fetch = async (url, opts) => {
      if (opts?.body) sent.push([url, JSON.parse(opts.body)]);
      if (url === "/api/settings") return { ok: true, json: async () => sampleSettings() };
      return { ok: true, json: async () => ({ ok: true }) };
    };
    await view.loadSettings();
    view.settingsDraft.max_job_usd = "25";
    await view.saveTrainingLimit();
    assert.equal(sent.length, 0);
    assert.equal(view.confirmKey(), "settings-limit");
    assert.equal(view.settingsLimitAsk.amount, "25");
    await view.confirmTrainingLimit();
    assert.equal(sent.length, 1);
    assert.deepEqual(JSON.parse(JSON.stringify(sent[0][1])), {
      max_job_usd: "25", revision: "rev-train-1", confirm_increase: true,
    });
    // Lowering the limit saves directly without opening a confirm box.
    sent.length = 0;
    view.settingsDraft.max_job_usd = "5";
    await view.saveTrainingLimit();
    assert.equal(view.settingsLimitAsk, null);
    assert.equal(sent.length, 1);
    assert.equal(sent[0][1].confirm_increase, false);
    """
    )


def test_no_field_takes_a_token():
    html = panel_page.render()
    assert 'type="password"' not in html
    assert "#/settings/training" in html
    settings_html = html.split('class="pagebody settings-page"')[1]
    assert "token" not in settings_html.lower().replace("token_source", "")


def test_late_answer_does_not_overwrite_typed_values():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    let firstReply;
    let call = 0;
    globalThis.fetch = (url) => {
      if (url === "/api/settings") {
        call++;
        if (call === 1) return new Promise((resolve) => { firstReply = resolve; });
        return Promise.resolve({ ok: true, json: async () => sampleSettings() });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    };
    const slow = view.loadSettings();
    await view.loadSettings();
    view.settingsDraft["preview.fps"] = 22;
    firstReply({ ok: true, json: async () => sampleSettings({ device: { values: {
      ...sampleSettings().device.values, "preview.fps": 5,
    } } }) });
    await slow;
    assert.equal(view.settingsDraft["preview.fps"], 22);
    """
    )


def test_the_confirmed_limit_is_the_one_sent():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    const sent = [];
    globalThis.fetch = async (url, opts) => {
      if (opts?.body) sent.push([url, JSON.parse(opts.body)]);
      if (url === "/api/settings") return { ok: true, json: async () => sampleSettings() };
      return { ok: true, json: async () => ({ ok: true }) };
    };
    await view.loadSettings();
    view.settingsDraft.max_job_usd = "15";
    await view.saveTrainingLimit();
    assert.equal(view.settingsLimitAsk.amount, "15");
    assert.equal(view.settingsLimitAsk.revision, "rev-train-1");
    // Even if the draft and server revision mutate while the dialog is open,
    // confirming sends the exact amount and revision that were shown.
    view.settingsDraft.max_job_usd = "500";
    view.settingsData.training.revision = "rev-train-99";
    await view.confirmTrainingLimit();
    assert.equal(sent.length, 1);
    assert.deepEqual(JSON.parse(JSON.stringify(sent[0][1])), {
      max_job_usd: "15", revision: "rev-train-1", confirm_increase: true,
    });
    """
    )


def test_typing_closes_the_limit_question():
    html = panel_page.render()
    assert 'id="set-limit-usd"' in html
    assert "onTrainingLimitInput" in html
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    let current = sampleSettings();
    globalThis.fetch = async (url) => {
      if (url === "/api/settings") return { ok: true, json: async () => current };
      return { ok: true, json: async () => ({ ok: true }) };
    };
    await view.loadSettings();
    view.settingsDraft.max_job_usd = "15";
    await view.saveTrainingLimit();
    assert.ok(view.settingsLimitAsk);
    view.onTrainingLimitInput();
    assert.equal(view.settingsLimitAsk, null);
    // Also closes if training.revision changes on refresh.
    await view.saveTrainingLimit();
    assert.ok(view.settingsLimitAsk);
    current = sampleSettings({ training: { max_job_usd: "12.00", revision: "rev-train-2" } });
    await view.loadSettings();
    assert.equal(view.settingsLimitAsk, null);
    """
    )


def test_saving_one_section_keeps_what_was_typed_in_another():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    view.connected = true;
    view.status = { state: "DISCONNECTED" };
    let current = sampleSettings();
    globalThis.fetch = async (url, opts) => {
      if (url === "/api/settings") return { ok: true, json: async () => current };
      if (url === "/api/settings/training") {
        const body = JSON.parse(opts.body);
        current = sampleSettings({
          training: { max_job_usd: body.max_job_usd, revision: "rev-train-2" },
        });
        return { ok: true, json: async () => ({ ok: true }) };
      }
      return { ok: true, json: async () => ({ ok: true }) };
    };
    await view.loadSettings();
    view.settingsDraft["datasets.write_root"] = "/data/unsaved_folder";
    view.settingsDraft.max_job_usd = "5";
    await view.saveTrainingLimit();
    assert.equal(view.settingsDraft.max_job_usd, "5");
    assert.equal(view.settingsSectionDirty("training"), false);
    assert.equal(view.settingsDraft["datasets.write_root"], "/data/unsaved_folder");
    assert.equal(view.settingsSectionDirty("storage"), true);
    """
    )


def test_a_refresh_does_not_undo_another_tabs_change():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    view.connected = true;
    view.status = { state: "DISCONNECTED" };
    let current = sampleSettings();
    const sent = [];
    globalThis.fetch = async (url, opts) => {
      if (opts?.body) sent.push([url, JSON.parse(opts.body)]);
      if (url === "/api/settings") return { ok: true, json: async () => current };
      return { ok: true, json: async () => ({ ok: true, backup: "b.bak", changed: [] }) };
    };
    await view.loadSettings();
    // User only edits preview.quality; another tab changed preview.fps from 15 to 7.
    view.settingsDraft["preview.quality"] = 55;
    current = sampleSettings({
      device: {
        revision: "rev-dev-2",
        values: { ...sampleSettings().device.values, "preview.fps": 7 },
      },
    });
    await view.loadSettings();
    assert.equal(view.settingsDraft["preview.fps"], 7);
    assert.equal(view.settingsDraft["preview.quality"], 55);
    await view.saveDeviceSettings("recording");
    const call = sent.find(([u]) => u === "/api/settings/device");
    assert.ok(call);
    assert.deepEqual(JSON.parse(JSON.stringify(call[1].changes)), { "preview.quality": 55 });
    assert.equal(call[1].revision, "rev-dev-2");
    """
    )


def test_reload_keeps_what_was_typed():
    _run_panel_script(
        _SAMPLE
        + """
    view.operator = true;
    view.connected = true;
    view.status = { state: "DISCONNECTED" };
    let current = sampleSettings();
    let postError = "Disconnect the arms first.";
    globalThis.fetch = async (url) => {
      if (url === "/api/settings") return { ok: true, json: async () => current };
      return { ok: false, status: 409, json: async () => ({ ok: false, error: postError }) };
    };
    await view.loadSettings();
    view.settingsDraft["preview.quality"] = 44;
    // Non-file-change 409 (e.g. connected arm) does NOT show Reload.
    await view.saveDeviceSettings("recording");
    assert.equal(view.settingsConflict, false);
    // File-changed 409 DOES show Reload.
    postError = "The file changed. Reload settings.";
    await view.saveDeviceSettings("recording");
    assert.equal(view.settingsConflict, true);
    current = sampleSettings({
      device: {
        revision: "rev-dev-2",
        values: { ...sampleSettings().device.values, "preview.fps": 9 },
      },
    });
    await view.reloadSettings();
    assert.equal(view.settingsConflict, false);
    assert.equal(view.settingsError, "");
    assert.equal(view.settingsDraft["preview.quality"], 44);
    assert.equal(view.settingsDraft["preview.fps"], 9);
    assert.equal(view.settingsData.device.revision, "rev-dev-2");
    """
    )
