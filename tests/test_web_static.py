"""Static-page regression checks (the page itself is not exercised by a browser in CI)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "armlab/web/static"


def own_files(*suffixes: str) -> list[Path]:
    """The panel's own files: everything but vendored third-party code."""
    return sorted(
        p
        for p in STATIC.rglob("*")
        if p.suffix in suffixes and "vendor" not in p.parts and not p.name.startswith("alpine")
    )


def panel_scripts() -> list[Path]:
    """The panel's classic scripts, in the order index.html loads them (Alpine excluded)."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    paths = re.findall(r'<script defer src="/static/([^"]+)"', html)
    return [STATIC / p for p in paths if not p.startswith("alpine")]


def panel_js() -> str:
    """The classic scripts joined: they share one global scope in the browser."""
    return "\n".join(p.read_text(encoding="utf-8") for p in panel_scripts())


def test_init_is_not_called_twice():
    """Alpine calls ``init()`` itself; ``x-init="init()"`` as well opened two WebSockets (M0 bug).

    The second socket replaced the first one's ping timer, so the server dropped it after 2 s and
    the page flapped between connected and disconnected.
    """
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = panel_js()
    assert re.search(r"\binit\s*\(\)\s*\{", js), "panel() defines init()"
    assert not re.search(r'x-init\s*=\s*"\s*init\(\)', html)


def test_javascript_parses():
    import shutil

    node = shutil.which("node")
    if node is None:
        return  # optional locally; CI runners ship node
    scripts = own_files(".js", ".mjs")
    assert scripts
    for path in scripts:
        out = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        assert out.returncode == 0, out.stderr


def test_no_cdn_references():
    for path in own_files(".html", ".js", ".mjs", ".css", ".json"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"https?://(?!127\.0\.0\.1|localhost|www\.w3\.org/)", text), path.name


def test_m1_features_referenced():
    js = panel_js()
    assert "calib_write" in js
    assert "/api/camera/snapshot.jpg" in js


def test_m3_rest_and_park_referenced():
    js = panel_js()
    for name in ("rest_save", "rest_go", "park"):
        assert re.search(rf"""["']{name}["']""", js), name
    assert "/api/stop" in js
    assert re.search(r"""["']disconnect["']\s*,\s*\{\s*park\s*:\s*true\s*\}""", js)


def test_allowed_mirror_parking_has_no_commands():
    js = panel_js()
    block = re.search(r"const\s+ALLOWED\s*=\s*\{(.*?)\};", js, re.S)
    assert block, "ALLOWED table not found"
    parking = re.search(r"\bPARKING\s*:\s*\[([^\]]*)\]", block.group(1))
    assert parking, "PARKING missing from ALLOWED"
    assert parking.group(1).strip() == ""


def test_allowed_mirror_matches_state_table():
    from armlab.state import ALLOWED

    js = panel_js()
    block = re.search(r"const\s+ALLOWED\s*=\s*\{(.*?)\};", js, re.S).group(1)
    parsed = {
        st: set(re.findall(r"""["'](\w+)["']""", body))
        for st, body in re.findall(r"\b([A-Z]+)\s*:\s*\[([^\]]*)\]", block)
    }
    expected = {s.value: {c.value for c in cmds} for s, cmds in ALLOWED.items()}
    assert parsed == expected


def test_m2_camera_preview_referenced():
    js = panel_js()
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "/api/camera.mjpg" in js
    assert re.search(r"""["']preview_set["']""", js)
    # The stream URL is set imperatively on one x-ref'd <img>, never through a reactive :src.
    assert 'x-ref="cam"' in html
    assert not re.search(r":src\s*=", html)
    assert not re.search(r'x-init\s*=\s*"\s*init\(\)', html)


def test_m4_recording_referenced():
    js = panel_js()
    for name in ("record_start", "record_next", "record_rerecord", "record_stop"):
        assert re.search(rf"""["']{name}["']""", js), name
    assert "/api/datasets" in js
    # Client-side dataset name check must agree with the server's.
    assert "^[a-z0-9][a-z0-9_-]{0,63}$" in js


def test_user_paced_recording_referenced():
    js = panel_js()
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in (
        "countdown_s",
        "timer_running",
        "next_queued",
        "requestAnimationFrame",
        "AudioContext",
        "ArrowRight",
        "ArrowLeft",
        "Escape",
    ):
        assert name in js, name
    # The reset timer is gone: record_start must not send reset_s.
    payload = re.search(r"""["']record_start["']\s*,\s*\{(.*?)\}\s*\)""", js, re.S)
    assert payload, "record_start payload not found"
    assert "countdown_s" in payload.group(1)
    assert "reset_s" not in payload.group(1)
    assert "form.reset_s" not in html
    assert not re.search(r'x-init\s*=\s*"\s*init\(\)', html)


def test_space_stays_estop():
    js = panel_js()
    onkey = re.search(r"onKey\(ev\)\s*\{(.*?)\n    \},", js, re.S)
    assert onkey, "onKey not found"
    body = onkey.group(1)
    assert re.search(r"""ev\.code\s*===\s*["']Space["'][^}]*this\.estop\(\)""", body, re.S)


def test_panel_reconciles_pending_next_and_ignores_double_click():
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for this panel regression test")

    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const sent = [];
const context = vm.createContext({
  crypto: require("node:crypto").webcrypto,
  performance, setTimeout, clearTimeout, AbortSignal,
  fetch: async (url, options) => {
    sent.push([url, options.body && JSON.parse(options.body)]);
    const type = options.method === "POST" ? "pending" : "ack";
    return { ok: true, json: async () => ({ type }) };
  },
});
for (const file of process.argv.slice(1)) {
  vm.runInContext(fs.readFileSync(file, "utf8"), context);
}
vm.runInContext(`
  const view = panel();
  view.status = { state: "RESETTING", job: { phase: "ready", phase_token: "ready-1" } };
  globalThis.verify = async (assert, sent) => {
    assert.equal(view.recordNext({ detail: 1 }), undefined);
    view.statusReady = true;
    view.operator = true;
    const first = view.recordNext({ detail: 1 });
    assert(view.pendingCommand);
    assert.equal(view.recordNext({ detail: 1 }), undefined);
    await first;
    assert.equal(view.pendingCommand, null);
    assert.equal(sent[0][1].args.expected_phase_token, "ready-1");
    assert.equal(sent[1][0], "/api/cmd/" + sent[0][1].request_id);
    view.status.job = { phase: "countdown", phase_token: "countdown-1" };
    assert.equal(view.recordNext({ detail: 2 }), undefined);
    assert.equal(sent.length, 2);
    view.status.worker_stale = true;
    assert.equal(view.recNextEnabled(), false);
    assert.equal(view.stopEnabled(), true);
  };
`, context);
context.verify(assert, sent).catch((err) => { console.error(err); process.exitCode = 1; });
"""
    out = subprocess.run(
        [node, "-e", script, *map(str, panel_scripts())],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert out.returncode == 0, out.stderr


def test_heartbeat_does_not_run_on_a_timer():
    """Background tabs throttle timers (Chrome: once a minute); a setInterval ping let the agent
    drop the socket every ~13 s while the panel sat in a hidden tab (Orin run, 10.12.2026)."""
    js = panel_js()
    assert "setInterval(" not in js
    onmessage = js[js.index("ws.onmessage") : js.index("ws.onclose")]
    assert 'ws.send("ping")' in onmessage


def test_every_static_file_is_packaged_and_has_a_mime_type():
    from armlab.web.app import MIME_TYPES

    for path in STATIC.rglob("*"):
        if path.is_dir() or path.name.startswith("."):
            continue
        # package-data: web/static/* and web/static/**/*
        assert path.is_relative_to(STATIC)
        if path.suffix not in {".html", ".md", ".txt", ""}:
            assert path.suffix in MIME_TYPES, path.name


def test_package_data_includes_subfolders():
    pyproject = (STATIC.parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    assert '"web/static/**/*"' in pyproject


def test_the_wordmark_has_an_arm_for_each_theme_and_a_favicon():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    for name in ("arm-light.png", "arm-dark.png", "favicon.png", "apple-touch-icon.png"):
        assert f"/static/assets/brand/{name}" in html
        assert (STATIC / "assets/brand" / name).read_bytes().startswith(b"\x89PNG")
    # one image shows per theme, for the system setting and for a chosen theme
    assert ".logo-arm.for-dark { display: none; }" in css
    assert ':root[data-theme="dark"] .logo-arm.for-dark { display: block; }' in css
    assert html.count('name="theme-color"') == 2
    # the tab title follows the page and shows a red dot while recording
    router = (STATIC / "js/router.js").read_text(encoding="utf-8")
    assert "tabTitle()" in router and "REC" in router
    panel = (STATIC / "js/panel.js").read_text(encoding="utf-8")
    assert "document.title = this.tabTitle()" in panel
    assert "Content-Security-Policy" not in html  # images stay same-origin files, no data: needed


PAGES = ("control", "record", "datasets", "jobs", "diagnostics", "settings")


def test_every_page_has_a_link_and_content_and_the_estop_is_on_all_of_them():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for page in PAGES:
        assert f'href="#/{page}"' in html, page
        assert f"page === '{page}'" in html, page
    # one emergency stop button, in the top bar, outside every page
    assert html.count('@click="estop()"') == 1
    assert html.index('@click="estop()"') < html.index("<main")


def test_routing_chooses_pages_and_sends_no_command():
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for this panel regression test")

    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const sent = [];
const location = { hash: "" };
const context = vm.createContext({
  assert, location, setTimeout, clearTimeout,
  fetch: async (url, options) => {
    sent.push([url, options?.method || "GET"]);
    return { ok: false };
  },
});
for (const file of process.argv.slice(1)) {
  vm.runInContext(fs.readFileSync(file, "utf8"), context);
}
const results = vm.runInContext(`
  const view = panel();
  view.$refs = {};
  const seen = [];
  const hashes = ["#/record", "#/datasets/user%2Fold", "#/health", "#/diagnostics", "#/nope", ""];
  for (const hash of hashes) {
    location.hash = hash;
    view.route();
    seen.push([view.page, view.selected, view.camWanted()]);
    if (hash === "#/health") assert.equal(location.hash, "#/diagnostics");
  }
  // a session found on opening the panel leads to the record page, only once
  view.followRecording("RESETTING");
  const first = location.hash;
  location.hash = "#/health";
  view.followRecording("RECORDING");
  ({ seen, first, second: location.hash });
`, context);
assert.deepEqual(JSON.parse(JSON.stringify(results.seen)), [
  ["record", null, false], ["datasets", "user/old", false],
  ["diagnostics", null, false], ["diagnostics", null, false],
  ["control", null, false], ["control", null, false],
]);
assert.equal(results.first, "#/record");
assert.equal(results.second, "#/health");
assert(sent.every(([url, method]) => method === "GET"), JSON.stringify(sent));
"""
    out = subprocess.run(
        [node, "-e", script, *map(str, panel_scripts())], capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr


def test_the_camera_streams_only_on_pages_that_show_it():
    js = panel_js()
    assert re.search(r"camWanted\(\)\s*\{\s*return CAMERA_PAGES\.includes\(this\.page\)", js)
    assert (STATIC / "index.html").read_text(encoding="utf-8").count('x-ref="cam"') == 1


def test_joint_values_map_to_urdf_angles():
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for this panel regression test")
    script = r"""
const assert = require("node:assert/strict");
import(require("node:url").pathToFileURL(process.argv[1])).then(({ toRadians }) => {
  const jaw = { lower: -0.2, upper: 1.8 };
  assert.equal(toRadians("shoulder_pan", 90, {}), Math.PI / 2);
  assert.equal(toRadians("wrist_roll", -180, {}), -Math.PI);
  assert.equal(toRadians("gripper", 0, jaw), -0.2);
  assert.equal(toRadians("gripper", 100, jaw), 1.8);
  assert.equal(toRadians("gripper", 150, jaw), 1.8);
  assert.equal(toRadians("elbow_flex", undefined, {}), null);
});
"""
    out = subprocess.run(
        [node, "-e", script, str(STATIC / "js/arm3d/mapping.mjs")],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert out.returncode == 0, out.stderr


def test_the_3d_model_matches_the_arm():
    import json
    import struct

    info = json.loads((STATIC / "assets/so101/so101.json").read_text(encoding="utf-8"))
    for arm in ("follower", "leader"):
        joints = [j["name"] for j in info["arms"][arm]["joints"] if j["type"] != "fixed"]
        assert sorted(joints) == sorted(
            ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]
        )
        data = (STATIC / "assets/so101" / info["arms"][arm]["model"]).read_bytes()
        magic, version, length = struct.unpack("<4sII", data[:12])
        assert (magic, version, length) == (b"glTF", 2, len(data))
        assert len(data) < 700_000
        size, kind = struct.unpack("<I4s", data[12:20])
        assert kind == b"JSON"
        names = {n.get("name") for n in json.loads(data[20 : 20 + size])["nodes"]}
        links = {info["arms"][arm]["root"]} | {j["child"] for j in info["arms"][arm]["joints"]}
        assert links <= names


def test_vendored_files_carry_their_licences():
    for name in ("vendor/three/LICENSE", "assets/so101/LICENSE", "vendor/fonts/Anton-OFL.txt"):
        assert (STATIC / name).is_file(), name
    pyproject = (STATIC.parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    assert "armlab/web/static/assets/so101/LICENSE" in pyproject


def test_episode_numbers_are_read_as_shown_in_the_panel():
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for this panel test")
    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const context = vm.createContext({});
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
const parse = (text) => JSON.parse(JSON.stringify(vm.runInContext("parseEpisodes", context)(text)));
assert.deepEqual(parse("1"), [0]);
assert.deepEqual(parse("5-7, 2, 6"), [1, 4, 5, 6]);
for (const bad of ["", "0", "a", "3-1", "1,", "1-9999"]) assert.equal(parse(bad), null, bad);
"""
    jobs_js = next(p for p in panel_scripts() if p.name == "jobs.js")
    done = subprocess.run(
        [node, "-e", script, str(jobs_js)], capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 0, done.stderr


def test_jobs_show_refusals_and_poll_once():
    js = (STATIC / "js/jobs.js").read_text(encoding="utf-8")
    cancel = re.search(r"async cancelJob\(id\) \{(.*?)\n    \},", js, re.S).group(1)
    assert "r.ok" in cancel and "jobActionError" in cancel
    log = re.search(r"async loadJobLog\(id\) \{(.*?)\n    \},", js, re.S).group(1)
    assert "jobLogError" in log and "catch" in log
    assert "jobsLoop" in js  # only the newest polling loop reschedules itself


def test_dataset_drawer_and_requests_follow_id_across_reordering():
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for this panel regression test")
    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const sent = [];
const location = { hash: "" };
const context = vm.createContext({
  assert, location, setTimeout, clearTimeout, assert,
  fetch: async (url, options) => {
    if (options?.body) sent.push(JSON.parse(options.body));
    return {ok: true, json: async () => ({user: "tester"})};
  },
});
for (const file of process.argv.slice(1)) vm.runInContext(fs.readFileSync(file, "utf8"), context);
vm.runInContext(`
  (async () => {
    const v = panel();
    v.page = "datasets";
    v.datasetsLoaded = true;
    const a = {name: "demo", dataset_id: "a", root_kind: "write"};
    const b = {name: "demo", dataset_id: "b", root_kind: "read"};
    v.datasets = [a, b];
    location.hash = "#/datasets/demo";
    v.route();
    assert.equal(v.selectedDataset(), null);
    v.openDataset("b");
    v.route();
    await v.prepareUpload(v.selectedDataset());
    v.datasets = [b, a];
    assert.equal(v.selectedDataset().id, "b");
    await v.startUpload();
    await v.sendToTarget(v.selectedDataset());
    v.datasets = [a];
    assert.equal(v.selectedDataset(), null);
  })()
`, context).then(() => {
  assert.deepEqual(sent.map(j => [j.kind, j.dataset, j.dataset_id]),
    [["hub_push", "demo", "b"], ["ssh_send", "demo", "b"]]);
}).catch(e => { console.error(e); process.exitCode = 1; });
"""
    out = subprocess.run(
        [node, "-e", script, *map(str, panel_scripts())], capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr


def test_the_panel_names_the_device_and_its_computer():
    """The header, the tab title and Settings say which device and which computer this is."""
    js = panel_js()
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "machineName()" in html and "machineName()" in js
    assert "T.machine" in html  # the full text stays available as a tooltip
    title = js[js.index("tabTitle() {") : js.index("followRecording(state)")]
    assert "deviceName()" in title and "machineName()" in title
    assert "c.host" in js


def test_the_camera_card_lists_every_camera_by_name():
    js = panel_js()
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "cameraKeys()" in html and "cameraChip(" in html and "status.cameras" in html
    assert "cameraChip(key)" in js and "T.camNoFrames" in js


def test_the_recording_checklist_names_a_silent_camera():
    js = panel_js()
    assert "T.checkCameraNamed(silent)" in js and "!silent.length" in js


def _run_panel_script(body: str) -> None:
    """Run ``body`` against the real panel scripts in Node with a fake fetch and fake timers."""
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for this panel regression test")
    script = (
        r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const timers = [];
const replies = [];  // what the next POSTs answer: "ack", "down" (network failure) or an error code
const context = vm.createContext({
  crypto: require("node:crypto").webcrypto,
  performance, AbortSignal,
  setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
  clearTimeout: () => {},
  fetch: async () => {
    const next = replies.shift() || "ack";
    if (next === "down") throw new Error("offline");
    const body = next === "ack" ? { type: "ack" } : next === "status" ? { type: "status" }
      : { type: "error", code: next, message: "m" };
    return { ok: true, json: async () => body };
  },
});
for (const file of process.argv.slice(1)) {
  vm.runInContext(fs.readFileSync(file, "utf8"), context);
}
context.assert = assert; context.replies = replies; context.timers = timers;
vm.runInContext(`globalThis.run = async () => { const view = panel(); view.statusReady = true;
"""
        + body
        + r"""
}`, context);
context.run().catch((err) => { console.error(err); process.exitCode = 1; });
"""
    )
    out = subprocess.run(
        [node, "-e", script, *map(str, panel_scripts())], capture_output=True, text=True, timeout=30
    )
    assert out.returncode == 0, out.stderr


def test_an_answer_that_is_not_an_ack_never_confirms_a_stop():
    _run_panel_script(
        """
    replies.push("status", "status", "status");
    await view.estop();
    assert.equal(view.estopState, "failed");
    assert(!view.log.some((e) => e.kind === "ack"), "no ok entry for an unconfirmed E-STOP");
    assert(view.toast.includes("estop"), "the failure is shown");
    const errors = view.log.filter((e) => e.kind === "error");
    assert.equal(errors.length, 1, "all three attempts are one line");
    assert.equal(view.log[0].count, 3);
    """
    )


def test_a_hidden_message_is_logged_once():
    _run_panel_script(
        """
    replies.push("down");
    await view.stop();
    view.addLog({ type: "error", cmd: "connect", code: "busy", message: "x" }, "connect");
    const lines = view.log.filter((e) => e.text.includes("connect"));
    assert.equal(lines.length, 1, "an error hidden behind a failed stop is logged once");
    """
    )


def test_every_error_code_and_failure_hint_has_a_user_message():
    """The panel must not print a raw code for anything the agent can send."""
    from armlab.protocol import ErrorCode, FailureHint

    codes = [c.value for c in ErrorCode]
    hints = [h.value for h in FailureHint]
    _run_panel_script(
        f"""
    for (const code of {codes!r}) assert(T.errors[code], "no text for error code " + code);
    for (const hint of {hints!r}) assert(T.hints[hint], "no text for failure hint " + hint);
    """
    )


def test_repeated_errors_are_counted():
    _run_panel_script(
        """
    const err = { type: "error", cmd: "connect", code: "busy", message: "state=ESTOP" };
    for (let i = 0; i < 3; i++) view.addLog(err, "connect");
    assert.equal(view.log.length, 1);
    assert.equal(view.log[0].count, 3);
    assert.equal(view.toastCount, 3);
    assert(timers.some((t) => t.ms === 5000), "a passing error clears itself");
    """
    )


def test_a_failed_stop_stays_and_nothing_hides_it():
    _run_panel_script(
        """
    replies.push("down");
    assert.equal(await view.stop(), false);
    const failed = view.toast;
    assert(failed);
    assert(!timers.some((t) => t.ms === 5000), "a failed stop must not expire by itself");
    view.showToast("passing", {});
    assert.equal(view.toast, failed, "a passing message must not replace a failed stop");
    assert(view.log.some((e) => e.text === "passing"), "the hidden message goes to the log");
    replies.push("ack");
    assert.equal(await view.stop(), true);
    assert.equal(view.toast, "", "a stop that worked clears its own failure");
    """
    )


def test_estop_shows_only_how_the_attempts_ended():
    _run_panel_script(
        """
    replies.push("down", "ack");
    await view.estop();
    assert.equal(view.estopState, "confirmed");
    assert.equal(view.toast, "", "a retry that worked leaves no error behind");
    const errors = view.log.filter((e) => e.kind === "error");
    assert.equal(errors.length, 1, "the failed attempt is logged");
    assert(view.log.some((e) => e.kind === "ack"));

    view.estopState = "";
    replies.push("down", "down", "down", "down", "down", "down");
    await view.estop();
    assert.equal(view.estopState, "failed");
    const estopFailed = view.toast;
    assert(estopFailed.includes("estop"));
    replies.push("down");
    await view.stop();
    assert.equal(view.toast, estopFailed, "a stop failure must not replace an unconfirmed E-STOP");
    replies.push("ack");
    await view.stop();
    assert.equal(view.toast, estopFailed, "a stop that worked must not clear an E-STOP failure");
    """
    )


def test_hardware_alerts_are_announced_to_screen_readers():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    estop_banner = 'role="alert" x-show="status.state === \'ESTOP\'"'
    assert estop_banner in html
    assert ":role=\"bannerClass() === 'danger' ? 'alert' : 'status'\"" in html


_FAKE_DOM = """
    const focused = [];
    const el = (name, extra = {}) => ({ name, isConnected: true, disabled: false, offsetParent: {},
      focus() { focused.push(name); document.activeElement = this; },
      setAttribute(k, v) { this[k] = v; }, contains(o) { return o === this; }, ...extra });
    globalThis.document = { body: el("body"), activeElement: null,
      querySelectorAll: () => [view.hiddenBox, view.shownBox].filter(Boolean),
      querySelector: () => view.drawer };
    document.activeElement = document.body;
    view.$nextTick = (fn) => fn();
    globalThis.requestAnimationFrame = (fn) => fn();
    globalThis.CSS = { escape: (text) => text };
"""


def test_focus_goes_into_a_confirm_box_and_back_to_its_opener():
    _run_panel_script(
        _FAKE_DOM
        + """
    const opener = el("save-button");
    document.activeElement = opener;
    view.hiddenBox = el("hidden", { offsetParent: null });
    view.shownBox = el("confirm");
    view.focusFor("confirm", true, () => view.visibleConfirm());
    assert.equal(document.activeElement.name, "confirm");        // into the visible box only
    assert.equal(view.shownBox.tabindex, "-1");
    // The box hides, but the browser still reports it as the active element until the next paint.
    view.shownBox.offsetParent = null;
    view.focusFor("confirm", false, () => null);
    assert.equal(document.activeElement.name, "save-button");    // back to the button that asked
    assert.deepEqual(view.focusBack, {});
    """
    )


def test_focus_is_not_taken_back_from_somewhere_the_user_went():
    _run_panel_script(
        _FAKE_DOM
        + """
    const opener = el("save-button");
    document.activeElement = opener;
    view.shownBox = el("confirm");
    view.focusFor("confirm", true, () => view.visibleConfirm());
    document.activeElement = el("name-field");                    // the user clicked a text field
    view.focusFor("confirm", false, () => null);
    assert.equal(document.activeElement.name, "name-field");
    """
    )


@pytest.mark.parametrize(
    ("field", "value"), [("disabled", "true"), ("isConnected", "false"), ("offsetParent", "null")]
)
def test_focus_is_not_given_to_an_opener_that_is_gone_or_disabled(field, value):
    _run_panel_script(
        _FAKE_DOM
        + f"""
    const opener = el("save-button");
    document.activeElement = opener;
    view.shownBox = el("confirm");
    view.focusFor("confirm", true, () => view.visibleConfirm());
    opener["{field}"] = {value};
    document.activeElement = document.body;
    view.focusFor("confirm", false, () => null);
    assert.equal(document.activeElement.name, "body");
    """
    )


def test_focus_returns_to_the_dataset_row_when_the_drawer_closes():
    _run_panel_script(
        _FAKE_DOM
        + """
    const row = el("dataset-link");
    document.activeElement = row;
    view.drawer = el("drawer");
    view.focusFor("drawer", true, () => document.querySelector(".drawer"));
    assert.equal(document.activeElement.name, "drawer");
    document.activeElement = document.body;                       // Esc: the drawer hides
    view.focusFor("drawer", false, () => null);
    assert.equal(document.activeElement.name, "dataset-link");
    """
    )


def test_focus_waits_for_a_box_that_is_not_shown_yet():
    _run_panel_script(
        _FAKE_DOM
        + """
    const row = el("dataset-link");
    document.activeElement = row;
    view.drawer = el("drawer", { offsetParent: null });              // x-show has not run yet
    let frames = 0;
    globalThis.requestAnimationFrame = (fn) => {
      if (++frames === 2) view.drawer.offsetParent = {};
      fn();
    };
    view.focusFor("drawer", true, () => document.querySelector(".drawer"));
    assert.equal(document.activeElement.name, "drawer");
    assert.equal(frames, 2);
    """
    )


def test_focus_finds_the_same_link_again_when_the_list_was_drawn_anew():
    _run_panel_script(
        _FAKE_DOM
        + """
    const row = el("old-link", { getAttribute: (k) => (k === "href" ? "#/datasets/x" : null) });
    document.activeElement = row;
    view.drawer = el("drawer");
    view.focusFor("drawer", true, () => document.querySelector(".drawer"));
    row.isConnected = false;                                        // the table re-rendered
    const fresh = el("new-link");
    const find = document.querySelector;
    document.querySelector = (q) => (q === 'a[href="#/datasets/x"]' ? fresh : find(q));
    view.drawer.offsetParent = null;                                // the drawer hides
    view.focusFor("drawer", false, () => null);
    assert.equal(document.activeElement.name, "new-link");
    """
    )


def test_focus_is_given_back_even_when_the_closing_box_is_not_hidden_yet():
    _run_panel_script(
        _FAKE_DOM
        + """
    const opener = el("save-button");
    document.activeElement = opener;
    view.shownBox = el("confirm");
    view.focusFor("confirm", true, () => view.visibleConfirm());
    // the state changed, the DOM has not: the box is still shown and still has the focus
    view.focusFor("confirm", false, () => null);
    assert.equal(document.activeElement.name, "save-button");
    """
    )


def test_enter_inside_the_drawer_never_advances_a_recording():
    _run_panel_script(
        """
    const calls = [];
    view.recordingActive = () => true;
    view.recordNext = () => calls.push("next");
    view.askRerecord = () => calls.push("rerecord");
    view.askStop = () => calls.push("stop");
    const key = (target, k) =>
      view.onKey({ key: k, code: k, target, repeat: false, preventDefault() {} });
    const inDrawer = { tagName: "ASIDE", closest: (s) => (s.includes(".drawer") ? {} : null) };
    const inBody = { tagName: "BODY", closest: () => null };
    for (const k of ["Enter", "ArrowRight", "ArrowLeft"]) key(inDrawer, k);
    assert.deepEqual(calls, [], "focus in the drawer is not focus on the recording");
    key(inBody, "Enter");
    assert.deepEqual(calls, ["next"]);
    """
    )


def test_a_late_opening_never_takes_the_focus_from_a_field_the_user_went_to():
    _run_panel_script(
        _FAKE_DOM
        + """
    document.activeElement = el("dataset-link");
    view.drawer = el("drawer", { offsetParent: null });              // not drawn yet
    const waiting = [];
    globalThis.requestAnimationFrame = (fn) => waiting.push(fn);
    view.focusFor("drawer", true, () => document.querySelector(".drawer"));
    document.activeElement = el("name-field");                        // the user clicked a field
    view.drawer.offsetParent = {};                                    // now the drawer is drawn
    waiting.shift()();
    assert.equal(document.activeElement.name, "name-field");
    """
    )


def test_closing_cancels_an_opening_that_is_still_waiting_for_its_frame():
    _run_panel_script(
        _FAKE_DOM
        + """
    document.activeElement = el("dataset-link");
    view.drawer = el("drawer", { offsetParent: null });
    const waiting = [];
    globalThis.requestAnimationFrame = (fn) => waiting.push(fn);
    view.focusFor("drawer", true, () => document.querySelector(".drawer"));
    view.focusFor("drawer", false, () => null);                       // closed before it was drawn
    view.drawer.offsetParent = {};
    while (waiting.length) waiting.shift()();
    assert.notEqual(document.activeElement.name, "drawer");
    """
    )


def test_a_box_that_replaces_another_keeps_the_first_opener():
    _run_panel_script(
        _FAKE_DOM
        + """
    const opener = el("disconnect-button");
    document.activeElement = opener;
    view.shownBox = el("first");
    view.focusFor("confirm", true, () => view.visibleConfirm(), false);
    view.shownBox = el("second");
    document.activeElement = el("first-button-inside");              // focus moved within the boxes
    view.focusFor("confirm", true, () => view.visibleConfirm(), true);
    assert.equal(view.focusBack.confirm.el.name, "disconnect-button");
    """
    )


def test_a_confirm_box_is_named_by_its_question_and_the_transfer_review_counts():
    _run_panel_script(
        _FAKE_DOM
        + """
    document.activeElement = el("button");
    const question = { textContent: "Disconnect now?" };
    view.shownBox = el("confirm", {
      classList: { contains: (c) => c === "confirm" },
      querySelector: () => question,
    });
    view.focusFor("confirm", true, () => view.visibleConfirm());
    assert.equal(view.shownBox.role, "group");
    assert.equal(view["shownBox"]["aria-label"], "Disconnect now?");
    view.transferReview = { plan: {} };
    assert.equal(view.confirmKey(), "transfer");
    assert.equal(view.anyConfirmOpen(), true);
    view.closeConfirms();                                             // Esc cancels the review
    assert.equal(view.transferReview, null);
    assert.equal(view.anyConfirmOpen(), false);
    """
    )


def test_a_fresh_form_is_not_in_append_mode():
    """``:readonly="form.append"`` locks the dataset name when the key is missing (Alpine treats
    an undefined dotted value as present), so the form must carry an explicit ``false``."""
    _run_panel_script(
        """
    assert.equal(loadForm().append, false);
    assert.equal(view.form.append, false);
    globalThis.localStorage = { getItem: () => JSON.stringify({ dataset: "x", append: true }) };
    assert.equal(loadForm().append, false);
    assert.equal(loadForm().dataset, "x");
    """
    )


def test_diagnostics_values_distinguish_missing_zero_and_camera_sources():
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for this panel regression test")
    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const context = vm.createContext({assert});
for (const file of process.argv.slice(1)) vm.runInContext(fs.readFileSync(file, "utf8"), context);
vm.runInContext(`
  const view = panel();
  view.cfg = {robot: {port: "/dev/mock"},
    cameras: {front: {fps: 30}, rear: {fps: 15}, extra: {fps: 10}}};
  view.status = {metrics: {tick_jitter_p99_ms: 0, estop_latency_ms: null}, ports: {follower: false},
    camera: {age_ms: 12, preview_age_ms: 200, fps: 0, preview_watched: true},
    cameras: {front: {primary: true, age_ms: 12, ready: true}, rear: {age_ms: 480, ready: false}},
    host: {cpu_agent_pct: 0, cpu_total_pct: null, temp_c: 32, disk_free_gb: 0},
    health_samples: {follower: {age_ms: 40, live: true}}, voltage_v: {follower: 0}};
  view.statusReady = true;
  view.diagnosticNow = 1000;
  recordDiagnosticStatus(view.status, 980, true);
  const rows = Object.fromEntries(view.diagnosticSections().flatMap(s => s.rows)
    .map(r => [r.key, r.value]));
  assert.equal(rows.tick_jitter_p99_ms, "0 ms");
  assert.equal(rows.estop_latency_ms, T.none);
  assert.equal(rows.cpu_agent_pct, "0 %");
  assert.equal(rows.cpu_total_pct, T.diagnostics.linuxOnly);
  assert.equal(rows.disk_free_gb, "0 GB");
  assert.equal(rows["camera:front:age"], "32 ms");
  assert.equal(rows["camera:front:preview"], "220 ms");
  assert.equal(rows["camera:front:fps"], "0 fps");
  assert.equal(rows["camera:rear:preview"], T.none);
  assert.equal(rows["camera:rear:fps"], T.none);
  assert.equal(rows["camera:rear:ready"], T.diagnostics.no);
  assert.equal(rows["camera:extra:ready"], T.none);
  assert.equal(rows["camera:rear:configured"], "15 fps");
  assert.equal(view.diagnosticPort("follower"), "/dev/mock · " + T.portMissing);
  assert.equal(view.diagnosticHealthAge("follower"), T.diagnostics.sampleAge("60 ms", false));
  assert.equal(view.diagnosticRobotRows("follower")[0].value, "0 V");
  assert.equal(view.calibRows().length, 2);
  assert.equal(view.calibRows()[0].mark, T.none);
  assert.equal(view.calibRows()[0].good, false);
  assert.deepEqual(JSON.parse(JSON.stringify(view.recordCameraWarnings())), ["rear"]);
  view.status.state = "RECORDING"; view.connected = true;
  assert.equal(Boolean(view.recordPreviewWarning()), false);
  view.status.camera.preview = "normal"; view.status.camera.preview_stale = true;
  assert.equal(Boolean(view.recordPreviewWarning()), true);
`, context);
"""
    result = subprocess.run(
        [node, "-e", script, *map(str, panel_scripts())], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr


def test_diagnostics_history_is_bounded_and_renders_only_when_visible():
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for this panel regression test")
    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const context = vm.createContext({assert, document: {hidden: false}});
for (const file of process.argv.slice(1)) vm.runInContext(fs.readFileSync(file, "utf8"), context);
vm.runInContext(`
  const history = new DiagnosticHistory();
  for (let s = 0; s < 120; s++) history.add(s * 1000, {value: s});
  assert.equal(history.slots.length, 60);
  assert.equal(history.window(119000)[0].value, 60);
  assert.equal(history.window(119000)[59].value, 119);
  assert.equal(history.window(180000).filter(Boolean).length, 0);
  assert.equal(history.slots.filter(Boolean).length, 0);
  history.add(200000, {value: 0}); history.add(201000, {value: null});
  history.add(203000, {value: 8});
  const path = diagnosticPath(history.window(203000), "value");
  assert.equal(path.match(/M/g).length, 2);
  assert.equal(diagnosticPath(history.window(203000), "missing"), "");
  const view = panel();
  diagnosticOwner = view;
  view.page = "control";
  recordDiagnosticStatus({hz: 60}, 1000, true);
  recordDiagnosticStatus({hz: 99}, 1500, true);
  assert.equal(diagnosticHistory.window(1500).at(-1).hz, 60);
  recordDiagnosticStatus({hz: 99}, 2000, false);
  assert.equal(diagnosticHistory.window(2000).at(-1), null);
  recordDiagnosticStatus({hz: 99, worker_stale: true}, 3000, true);
  assert.equal(diagnosticHistory.window(3000).at(-1), null);
  renderDiagnostics(3000);
  assert.equal(view.diagnosticNow, 0);
  view.page = "diagnostics"; document.hidden = true;
  renderDiagnostics(4000); assert.equal(view.diagnosticNow, 0);
  document.hidden = false;
  renderDiagnostics(4000); assert.equal(view.diagnosticNow, 4000);
  assert.ok(view.diagnosticPaths.hz);
  renderDiagnostics(4500); assert.equal(view.diagnosticNow, 4000);
  resetDiagnosticConnection();
  renderDiagnostics(5000); assert.equal(view.diagnosticPaths.hz, undefined);
`, context);
"""
    result = subprocess.run(
        [node, "-e", script, *map(str, panel_scripts())], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr


def test_diagnostics_round_trip_uses_existing_heartbeat_and_rejects_late_pongs():
    import shutil

    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required for this panel regression test")
    script = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
let now = 0, timer = 0;
const sockets = [];
class Socket {
  static OPEN = 1;
  constructor() { this.readyState = 1; this.sent = []; sockets.push(this); }
  send(text) { this.sent.push(text); }
  close() { this.readyState = 3; this.onclose({code: 1000}); }
}
const context = vm.createContext({
  assert, sockets, WebSocket: Socket, performance: {now: () => now},
  location: {protocol: "http:", host: "localhost"}, document: {hidden: false},
  time: (value) => { now = value; }, setTimeout: () => ++timer, clearTimeout: () => {},
});
for (const file of process.argv.slice(1)) vm.runInContext(fs.readFileSync(file, "utf8"), context);
vm.runInContext(`
  const view = panel(); view.$refs = {}; view.page = "diagnostics";
  view.open(); const ws = sockets[0]; ws.onopen();
  let seq = 0;
  const status = (at) => {
    time(at);
    ws.onmessage({data: JSON.stringify({type: "status", state: "IDLE", seq: ++seq, job: {}})});
  };
  const pong = (at, id) => { time(at); ws.onmessage({data: "pong:" + id}); };
  assert.equal(ws.sent.at(-1), "ping");
  status(500); assert.equal(ws.sent.at(-1), "ping:1");
  const timer = view.statusTimer;
  pong(600, 9); assert.equal(diagnosticClock.rtt, null);
  pong(625, 1); assert.equal(diagnosticClock.rtt, 125);
  assert.equal(view.statusTimer, timer);
  assert.equal(diagnosticClock.received, 500);
  status(1000); assert.equal(ws.sent.at(-1), "ping");
  status(1500); assert.equal(ws.sent.at(-1), "ping:2");
  document.hidden = true; status(2000); assert.equal(ws.sent.at(-1), "ping");
  pong(2100, 2); assert.equal(diagnosticClock.rtt, 125);
  document.hidden = false; status(2500); assert.equal(ws.sent.at(-1), "ping:3");
  for (const at of [3000, 3500, 4000, 4500, 5000]) {
    status(at); assert.equal(ws.sent.at(-1), "ping");
  }
  status(5500); assert.equal(ws.sent.at(-1), "ping:4");
  pong(5500, 3); assert.equal(diagnosticClock.rtt, 125);
  pong(5500, 4); assert.equal(diagnosticClock.rtt, 0);
  view.page = "control"; status(6000); assert.equal(ws.sent.at(-1), "ping");
  ws.close(); view.open(); sockets[1].onopen();
  assert.equal(diagnosticClock.rtt, null);
  assert.equal(diagnosticHistory.slots.filter(Boolean).length, 0);
  pong(6100, 4); assert.equal(diagnosticClock.rtt, null);
`, context);
"""
    result = subprocess.run(
        [node, "-e", script, *map(str, panel_scripts())], capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 0, result.stderr


def test_diagnostics_duration_units_are_readable():
    _run_panel_script(
        """
    assert.equal(diagnosticValue(4.23, "ms"), "4.2 ms");
    assert.equal(diagnosticValue(88.9, "ms"), "89 ms");
    assert.equal(diagnosticValue(16069.2, "ms"), "16.1 s");
    assert.equal(diagnosticValue(60000, "ms"), "1.0 min");
    assert.equal(diagnosticValue(72266.9, "ms"), "1.2 min");
    assert.equal(diagnosticValue(0, "ms"), "0 ms");
    assert.equal(diagnosticValue(null, "ms"), T.none);
    assert.equal(diagnosticValue(16069.2, "GB"), "16069.2 GB");
    view.status.health_samples = {follower: {age_ms: 18463, live: false}};
    recordDiagnosticStatus(view.status, 1000, true);
    view.diagnosticNow = 1000;
    assert.equal(view.diagnosticHealthAge("follower"), T.diagnostics.sampleAge("18.5 s", true));
    """
    )


def test_diagnostics_inactive_preview_has_no_age_or_fps_samples():
    _run_panel_script(
        """
    view.status.cameras = {front: {primary: true, ready: true, age_ms: 20}, rear: {ready: true}};
    view.status.camera = {preview: "normal", preview_watched: true, fps: 30, preview_age_ms: 20};
    const rows = () => Object.fromEntries(view.diagnosticSections().find(s => s.key === "cameras")
      .rows.map(r => [r.key, r]));
    recordDiagnosticStatus(view.status, 1000, true);
    view.diagnosticNow = 1000;
    assert.equal(rows()["camera:front:preview"].value, "20 ms");
    assert.equal(rows()["camera:front:fps"].value, "30 fps");
    // The last JPEG still counts in rolling FPS after the final viewer disconnects.
    view.status.camera = {preview: "normal", preview_watched: false, fps: 5, preview_age_ms: 1020};
    recordDiagnosticStatus(view.status, 2000, true);
    view.diagnosticNow = 2000;
    for (const field of ["preview", "fps"]) {
      const key = "camera:front:" + field;
      assert.equal(rows()[key].value, T.diagnostics.notStreaming);
      assert.equal(rows()[key].chart, false);
      assert.equal(diagnosticHistory.window(2000).at(-1)[key], null);
    }
    assert.equal(rows()["camera:front:age"].value, "20 ms");
    assert.equal(rows()["camera:rear:preview"].value, T.none);
    // A viewer attached but with a stalled encoder still sees the actual old JPEG age and zero FPS.
    view.status.camera = {preview: "normal", preview_watched: true, fps: 0, preview_age_ms: 2020};
    recordDiagnosticStatus(view.status, 3000, true);
    view.diagnosticNow = 3000;
    assert.equal(rows()["camera:front:preview"].value, "2.0 s");
    assert.equal(rows()["camera:front:fps"].value, "0 fps");
    assert.notEqual(rows()["camera:front:preview"].chart, false);
    // Old agents do not expose the subscription state; use zero vs nonzero JPEG FPS.
    delete view.status.camera.preview_watched;
    assert.equal(rows()["camera:front:preview"].value, T.diagnostics.notStreaming);
    view.status.camera.fps = 2;
    assert.equal(rows()["camera:front:preview"].value, "2.0 s");
    view.status.camera.preview = "off";
    assert.equal(rows()["camera:front:preview"].value, T.diagnostics.notStreaming);
    """
    )
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'x-show="m.chart !== false && diagnosticPaths[m.key]"' in html


def test_diagnostics_camera_warnings_highlight_unready_and_stale_values():
    _run_panel_script(
        """
    view.status.cameras = {
      healthy: {age_ms: 10, ready: true}, waiting: {age_ms: 201, ready: false},
      stale: {age_ms: 501, ready: false}, broken: {problem: "no frames", ready: false},
    };
    recordDiagnosticStatus(view.status, 1000, true);
    view.diagnosticNow = 1000;
    const rows = Object.fromEntries(view.diagnosticSections().find(s => s.key === "cameras")
      .rows.map(r => [r.key, r]));
    assert.equal(rows["camera:healthy:age"].level, "");
    assert.equal(rows["camera:healthy:ready"].level, "");
    assert.equal(rows["camera:waiting:ready"].level, "warn");
    assert.equal(rows["camera:waiting:age"].level, "");
    assert.equal(rows["camera:stale:age"].level, "warn");
    assert.equal(rows["camera:broken:age"].level, "danger");
    assert.equal(rows["camera:broken:age"].value, T.none);
    assert.equal(rows["camera:broken:ready"].level, "danger");
    """
    )
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert ":class=\"m.level || ''\"" in html
    assert ".diagnostic-tiles .tile.warn" in css
    assert ".diagnostic-tiles .tile.danger" in css


def test_diagnostics_rtt_path_bridges_clock_slot_jitter_but_not_real_gaps():
    _run_panel_script(
        """
    const history = new DiagnosticHistory();
    const sample = (at, rtt) => history.add(at, {rtt, rttAt: at, camera: rtt});
    sample(1990, 4); sample(3010, 5); // healthy 1.02s spacing, skipped clock slot 2
    assert.equal(diagnosticPath(history.window(3010), "rtt").match(/M/g).length, 1);
    assert.equal(diagnosticPath(history.window(3010), "camera").match(/M/g).length, 2);
    sample(5050, 8); // a missing RTT is still a break
    assert.equal(diagnosticPath(history.window(5050), "rtt").match(/M/g).length, 2);
    history.clear(); sample(1990, 4); history.add(2000, {rtt: null}); sample(3010, 5);
    assert.equal(diagnosticPath(history.window(3010), "rtt").match(/M/g).length, 2);
    history.clear(); sample(1001, 4); sample(2999, 5); // near 2s even in adjacent slots
    assert.equal(diagnosticPath(history.window(2999), "rtt").match(/M/g).length, 2);
    """
    )


def test_diagnostics_snapshot_age_and_history_are_page_wide():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert html.count('x-text="diagnosticSnapshotText()"') == 1
    assert html.count('x-text="T.diagnostics.history"') == 1
    assert html.index('class="diagnostics-summary hint"') < html.index(
        'x-text="T.diagnostics.robot"'
    )
    _run_panel_script(
        """
    const sections = view.diagnosticSections();
    assert(sections.every(s => !s.detail || !s.detail.includes("Snapshot age")));
    const cpu = sections.find(s => s.key === "system").rows.find(r => r.key === "cpu_total_pct");
    assert.equal(cpu.label, "CPU total (all cores)");
    assert.equal(cpu.value, "— (Linux only)");
    view.status.host = {cpu_total_pct: 22.5};
    assert.equal(view.diagnosticSections().find(s => s.key === "system")
      .rows.find(r => r.key === "cpu_total_pct").value, "22.5 %");
    """
    )
