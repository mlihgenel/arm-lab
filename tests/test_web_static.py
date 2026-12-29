"""Static-page regression checks (the page itself is not exercised by a browser in CI)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from tests import panel_page

STATIC = Path(__file__).resolve().parent.parent / "armlab/web/static"


def own_files(*suffixes: str) -> list[Path]:
    """The panel's own files: everything but vendored third-party code."""
    return sorted(
        p
        for p in STATIC.rglob("*")
        if p.suffix in suffixes and "vendor" not in p.parts and not p.name.startswith("alpine")
    )


def panel_scripts() -> list[Path]:
    """The panel's classic scripts, in the order the page loads them (Alpine excluded)."""
    html = panel_page.html()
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
    html = panel_page.html()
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
        # react.dev/errors/ is text in React's own error messages, nothing is loaded from there
        # and the bridge is in the command that a person copies to connect an AI app
        version = r"\$\{[^{}]*(?:\$\{\w+\})?[^{}]*\}"  # chosen while the panel runs
        bridge = rf"github\.com/mlihgenel/arm-lab{version}#subdirectory=mcp-bridge"
        allowed = rf"127\.0\.0\.1|localhost|www\.w3\.org/|react\.dev/errors/|{bridge}"
        assert not re.search(rf"https?://(?!{allowed})", text), path.name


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


def test_allowed_mirror_parking_has_no_command_but_the_one_by_hand():
    """The agent takes it only while the simulated arm is moved by hand, never while it parks."""
    js = panel_js()
    block = re.search(r"const\s+ALLOWED\s*=\s*\{(.*?)\};", js, re.S)
    assert block, "ALLOWED table not found"
    parking = re.search(r"\bPARKING\s*:\s*\[([^\]]*)\]", block.group(1))
    assert parking, "PARKING missing from ALLOWED"
    assert parking.group(1).strip() == '"sim_joints"'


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
    html = panel_page.html()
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
    html = panel_page.html()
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
    payload = re.search(r"async recordStart\(\).*?const args = \{(.*?)\};", js, re.S)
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
    drop the socket every ~13 s while the panel sat in a hidden tab."""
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


def test_every_page_has_the_icon_of_arm_lab_in_its_tab():
    """The panel, the list of devices that `armlab open` shows first, and the old panel."""
    pages = {
        "panel": (STATIC.parents[2] / "web/index.html").read_text(encoding="utf-8"),
        "devices": (STATIC / "launcher.html").read_text(encoding="utf-8"),
        "old panel": panel_page.html(),
    }
    icons = ("favicon.svg", "favicon.png", "apple-touch-icon.png")
    for page, html in pages.items():
        for name in icons:
            assert f'href="/static/assets/brand/{name}"' in html, page
    for name in ("favicon.png", "apple-touch-icon.png"):
        assert (STATIC / "assets/brand" / name).read_bytes().startswith(b"\x89PNG")
    for theme in ("light", "dark"):
        assert f"/static/assets/brand/logo-{theme}.svg" in pages["devices"]


def test_the_logo_is_the_same_drawing_everywhere():
    """The gripper: alone in the panel, in the orange box of the icon, and there beside the name."""
    root = STATIC.parents[2]
    brand = STATIC / "assets/brand"
    paths = re.compile(r'"(M[^"]+)"')

    def points(drawing):
        return [float(number) for number in re.findall(r"-?\d+\.?\d*", drawing)]

    icon = (brand / "favicon.svg").read_text(encoding="utf-8")
    logo = (root / "web/src/shell/Logo.tsx").read_text(encoding="utf-8")
    ink, accent = re.findall(r'^const (?:INK|ACCENT) = "(M[^"]+)"', logo, re.M)
    for panel, copy in zip((ink, accent), paths.findall(icon), strict=True):
        assert re.sub(r"[^A-Z]", "", panel) == re.sub(r"[^A-Z]", "", copy)
        # the panel has it where it stood in the older logo, 52.5 to the right and 109 down
        moved = [n - (109 if i % 2 else 52.5) for i, n in enumerate(points(panel))]
        assert moved == pytest.approx(points(copy), abs=0.11)
    for theme in ("light", "dark"):
        drawing = (brand / f"logo-{theme}.svg").read_text(encoding="utf-8")
        assert all(path in drawing for path in paths.findall(icon))
        assert "<text" not in drawing  # GitHub does not have the font
        assert (root / f"docs/img/logo-{theme}.svg").read_text(encoding="utf-8") == drawing
        assert f"docs/img/logo-{theme}.svg" in (root / "README.md").read_text(encoding="utf-8")
    for file in brand.glob("*.svg"):
        svg = file.read_text(encoding="utf-8")
        assert svg.startswith("<svg") and "<script" not in svg, file.name


def test_the_old_panel_has_a_logo_for_each_theme():
    html = panel_page.html()
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    for theme in ("light", "dark"):
        assert f"/static/assets/brand/logo-wide-{theme}.svg" in html
        assert (STATIC / f"assets/brand/logo-wide-{theme}.svg").is_file()
    # one image shows per theme, for the system setting and for a chosen theme
    assert ".logo .for-dark { display: none; }" in css
    assert ':root[data-theme="dark"] .logo .for-dark { display: block; }' in css
    assert html.count('name="theme-color"') == 2
    # the tab title follows the page and shows a red dot while recording
    router = (STATIC / "js/router.js").read_text(encoding="utf-8")
    assert "tabTitle()" in router and "REC" in router
    panel = (STATIC / "js/panel.js").read_text(encoding="utf-8")
    assert "document.title = this.tabTitle()" in panel
    assert "Content-Security-Policy" not in html  # images stay same-origin files, no data: needed


PAGES = (
    "control",
    "simulation",
    "record",
    "datasets",
    "training",
    "run",
    "activity",
    "diagnostics",
    "settings",
)


def test_every_page_has_a_link_and_content_and_the_estop_is_on_all_of_them():
    html = panel_page.html()
    for page in PAGES:
        assert f'href="#/{page}"' in html, page
        assert f"page === '{page}'" in html, page
    # One visible emergency stop in each surface (the top bar is hidden in setup).
    assert html.count('@click="estop()"') == 2
    assert 'class="estop" x-show="!setupMode()"' in html
    assert html.index('@click="estop()"') < html.index("<main")
    assert html.rindex('@click="estop()"') > html.index('class="setup-dialog"')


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
const history = { replaceState: (a, b, url) => { location.hash = url; } };
const context = vm.createContext({
  assert, location, history, setTimeout, clearTimeout,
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
    assert re.search(r"camWanted\(\)\s*\{\s*return this\.cameraShown\(\)", js)
    assert panel_page.html().count('x-ref="cam"') == 1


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
for (const bad of ["", "0", "a", "3-1", "1,", "1-9999", "9007199254740992"]) {
  assert.equal(parse(bad), null, bad);
}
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
const history = { replaceState: (a, b, url) => { location.hash = url; } };
const context = vm.createContext({
  assert, location, history, setTimeout, clearTimeout, assert,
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
    html = panel_page.html()
    assert "machineName()" in html and "machineName()" in js
    assert "T.machine" in html  # the full text stays available as a tooltip
    title = js[js.index("tabTitle() {") : js.index("followRecording(state)")]
    assert "deviceName()" in title and "machineName()" in title
    assert "c.host" in js


def test_the_camera_card_lists_every_camera_by_name():
    js = panel_js()
    html = panel_page.html()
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
  document: { querySelector: () => null },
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
    html = panel_page.html()
    assert 'aria-live="assertive" aria-atomic="false" aria-relevant="additions"' in html
    assert 'aria-live="polite" aria-atomic="false" aria-relevant="additions"' in html
    assert 'x-for="notice in criticalAnnouncements"' in html
    assert 'x-for="notice in politeAnnouncements"' in html
    assert 'role="alert" x-show="status.state === \'ESTOP\'"' not in html


_FAKE_DOM = """
    const focused = [];
    const el = (name, extra = {}) => ({ name, isConnected: true, disabled: false, offsetParent: {},
      focus() { focused.push(name); document.activeElement = this; },
      setAttribute(k, v) { this[k] = v; }, contains(o) { return o === this; }, ...extra });
    globalThis.document = { body: el("body"), activeElement: null,
      querySelectorAll: () => [view.hiddenBox, view.shownBox].filter(Boolean),
      querySelector: (selector) => selector === ".pagetitle" ? view.heading : view.drawer };
    view.heading = el("page-heading");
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
def test_focus_returns_to_the_heading_when_opener_is_gone_or_disabled(field, value):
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
    assert.equal(document.activeElement.name, "page-heading");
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


def test_enter_inside_a_dataset_never_advances_a_recording():
    _run_panel_script(
        """
    const calls = [];
    view.recordingActive = () => true;
    view.recordNext = () => calls.push("next");
    view.askRerecord = () => calls.push("rerecord");
    view.askStop = () => calls.push("stop");
    const key = (target, k) =>
      view.onKey({ key: k, code: k, target, repeat: false, preventDefault() {} });
    const inDataset = { tagName: "H2", closest: (s) => (s.includes(".datasets-page") ? {} : null) };
    const inBody = { tagName: "BODY", closest: () => null };
    for (const k of ["Enter", "ArrowRight", "ArrowLeft"]) key(inDataset, k);
    assert.deepEqual(calls, [], "focus in a dataset is not focus on the recording");
    key(inBody, "Enter");
    assert.deepEqual(calls, ["next"]);
    """
    )


def test_recording_shortcuts_never_fire_on_other_pages_with_body_focus():
    _run_panel_script(
        """
    const calls = [];
    view.recordingActive = () => true;
    view.recordNext = () => calls.push("next");
    view.askRerecord = () => calls.push("rerecord");
    view.askStop = () => calls.push("stop");
    view.estop = () => calls.push("estop");
    const body = { tagName: "BODY", closest: () => null };
    for (const p of ["datasets", "training", "activity", "settings"]) {
      view.page = p;
      for (const k of ["Enter", "ArrowRight", "ArrowLeft", "Escape"]) {
        view.onKey({ key: k, code: k, target: body, repeat: false, preventDefault() {} });
      }
      assert.deepEqual(calls, [], "recording shortcuts must not fire on " + p);
    }
    view.onKey({ key: " ", code: "Space", target: body, repeat: false, preventDefault() {} });
    assert.deepEqual(calls, ["estop"], "Space still triggers E-STOP on other pages");
    """
    )


def test_an_open_menu_keeps_the_keys_and_a_closed_one_gives_them_back():
    _run_panel_script(
        """
    const calls = [];
    view.recordingActive = () => true;
    view.recordNext = () => calls.push("next");
    view.askRerecord = () => calls.push("rerecord");
    view.askStop = () => calls.push("stop");
    view.estop = () => calls.push("estop");
    const menu = { open: true, firstElementChild: { focus: () => calls.push("focus") } };
    const find = document.querySelector;
    document.querySelector = (q) => (q === ".menu[open]" ? (menu.open ? menu : null) : find(q));
    let kept = 0;
    const key = (target, k, code = k) =>
      view.onKey({ key: k, code, target, repeat: false, preventDefault() { kept += 1; } });
    const summary = { tagName: "SUMMARY", closest: () => null };
    const body = { tagName: "BODY", closest: () => null };
    for (const target of [summary, body])
      for (const k of ["Enter", "ArrowRight", "ArrowLeft"]) key(target, k);
    assert.deepEqual(calls, [], "an open menu has the keys, wherever the focus is");
    assert.equal(kept, 0, "the browser still gets them");
    key(body, " ", "Space");
    assert.deepEqual(calls, ["estop"], "Space is always the emergency stop");
    key(body, "Escape");
    assert.deepEqual([menu.open, calls.pop()], [false, "focus"], "Esc only closes the menu");
    assert.deepEqual(calls, ["estop"]);
    key(summary, "Enter");
    assert.deepEqual(calls, ["estop"], "Enter opens the menu");
    key(summary, "Escape");
    assert.deepEqual(calls, ["estop", "stop"], "with the menu closed Esc asks to finish again");
    """
    )
    assert "keydown" not in panel_page.html().split('class="menu control-menu"')[1].split(">")[0]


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
    html = panel_page.html()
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
    html = panel_page.html()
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
    html = panel_page.html()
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


def test_record_server_refusals_stay_with_the_relevant_field_and_can_be_retried():
    _run_panel_script(
        """
    view.operator = true; view.status.state = "IDLE";
    view.form = {dataset: "take", task: "task", episodes: 2, episode_s: 10, countdown_s: 0};
    let reply = {type: "error", cmd: "record_start", code: "range",
      message: "dataset 'take' already exists"};
    const requests = [];
    globalThis.fetch = async (url, options) => {
      requests.push(JSON.parse(options.body));
      return {ok: true, json: async () => reply};
    };
    await view.recordStart();
    assert.equal(view.recordFieldError("dataset"), reply.message);
    assert.equal(view.toast, "");
    assert(view.log[0].text.includes(reply.message));
    assert(view.recordStartEnabled());
    assert.equal(requests[0].args.countdown_s, 0);
    assert(!("reset_s" in requests[0].args));
    view.form.dataset = "another"; view.recordFormChanged();
    assert.equal(view.recordFieldError("dataset"), "");
    view.form.dataset = "take"; assert.equal(view.recordFieldError("dataset"), "");
    reply = {type: "error", code: "range", message: "not enough disk space: 1 GB free"};
    await view.recordStart();
    assert.equal(view.recordError("record_start", "disk"), reply.message);
    assert.equal(view.toast, "");
    view.form.episode_s = 2; view.recordFormChanged();
    assert.equal(view.recordError("record_start", "disk"), "");
    reply = {type: "error", code: "range",
      message: "camera not connected; recording needs a camera"};
    await view.recordStart();
    assert.equal(view.recordError("record_start", "camera"), reply.message);
    view.connected = true; view.status.cameras = {front: {ready: true}};
    view.clearResolvedRecordErrors();
    assert.equal(view.recordError("record_start", "camera"), "");
    reply = {type: "error", code: "range", message: "unexpected range problem"};
    await view.recordStart(); assert(view.toast.includes(reply.message));
    view.dismissToast();
    globalThis.fetch = async () => ({ok: false, status: 403,
      json: async () => ({detail: "Refused"})});
    await view.recordStart(); assert(view.toast.includes("Refused"));
    """
    )


def test_record_late_refusal_does_not_attach_to_edited_form_or_clear_append_on_failure():
    _run_panel_script(
        """
    view.operator = true; view.status.state = "IDLE";
    view.form = {dataset: "take", task: "task", episodes: 2, episode_s: 10, countdown_s: 0};
    let reply;
    globalThis.fetch = () => new Promise(resolve => { reply = resolve; });
    const pending = view.recordStart();
    view.form.dataset = "different"; view.recordFormChanged();
    reply({ok: true, json: async () => ({type: "error", code: "range",
      message: "dataset 'take' already exists"})});
    await pending;
    assert.equal(view.recordFieldError("dataset"), ""); assert.equal(view.toast, "");
    assert(view.log[0].text.includes("already exists"));
    view.datasets = [{name: "different", root_kind: "write"}];
    view.form.append = true; view.form.dataset_id = "id";
    globalThis.fetch = async () => ({ok: true, json: async () => ({type: "error", code: "range",
      message: "cannot continue: calibration mismatch"})});
    await view.recordStart();
    assert.equal(view.form.append, true);
    assert.equal(view.recordFieldError("dataset"), "cannot continue: calibration mismatch");
    globalThis.fetch = async () => ({ok: true, json: async () => ({type: "ack"})});
    await view.recordStart();
    assert.equal(view.form.append, false);
    assert.equal(view.recordError("record_start", "dataset"), "");
    """
    )


def test_record_next_camera_refusal_is_local_and_clears_when_phase_changes():
    _run_panel_script(
        """
    view.operator = true; view.status.state = "RESETTING";
    view.status.job = {dataset: "take", phase: "ready", phase_token: "ready-1"};
    const message = "Camera 'wrist' sends no frames: check the cable, " +
      "then disconnect and connect again.";
    globalThis.fetch = async () => ({ok: true,
      json: async () => ({type: "error", code: "busy", message})});
    await view.recordNext();
    assert.equal(view.recordError("record_next", "camera"), message);
    assert.equal(view.toast, "");
    view.status.job.phase_token = "ready-2"; view.clearResolvedRecordErrors();
    assert.equal(view.recordError("record_next", "camera"), "");
    """
    )


def test_dataset_action_errors_follow_the_dataset_id_and_clear_on_their_own_retry():
    _run_panel_script(
        """
    const a = {id: "a", name: "same"}, b = {id: "b", name: "same"};
    let selected = a, close = 0;
    view.selectedDataset = () => selected;
    view.closeDataset = () => { close++; };
    view.loadDatasets = async () => {};
    let resolve;
    globalThis.fetch = () => new Promise(r => { resolve = r; });
    const pending = view.deleteDataset(a);
    selected = b;
    resolve({ok: false, status: 403, json: async () => ({error: "denied"})});
    await pending;
    assert(view.datasetError("a", "delete").includes("denied"));
    assert.equal(view.datasetRowError("b"), "");
    view.episodesToDelete = "nonsense";
    await view.deleteEpisodes(b);
    assert.equal(view.datasetError("b", "episodes"), T.episodesBad);
    assert.equal(view.datasetError("b", "delete"), "");
    view.setDatasetError("b", "episodes", "");
    assert.equal(view.datasetRowError("b"), "");
    globalThis.fetch = async () => ({ok: true});
    await view.deleteDataset(a);
    assert.equal(view.datasetRowError("a"), "");
    assert.equal(close, 0); // deleting an old row must not close the newly opened drawer
    """
    )


def test_jobs_http_errors_and_late_log_responses_stay_with_their_rows():
    _run_panel_script(
        """
    view.loadJobs = async () => {};
    let failed = true;
    globalThis.fetch = async () => failed ? {ok: false, status: 403,
      json: async () => ({error: "cancel denied"})} : {ok: true};
    await view.cancelJob("a");
    assert(view.jobActionErrors.a.includes("cancel denied"));
    assert.equal(view.jobActionErrors.b, undefined);
    failed = false; await view.cancelJob("a");
    assert.equal(view.jobActionErrors.a, undefined);
    const requests = [];
    globalThis.fetch = (url) => new Promise(resolve => requests.push({url, resolve}));
    const first = view.toggleJobLog("a");
    const second = view.toggleJobLog("b");
    requests[0].resolve({ok: true, json: async () => ({log: "old output"})});
    await first;
    assert.equal(view.jobLog.id, "b"); assert.equal(view.jobLog.text, "");
    requests[1].resolve({ok: false, status: 403, json: async () => ({error: "log denied"})});
    await second;
    assert(view.jobLogErrors.b.includes("log denied"));
    assert.equal(view.jobLogErrors.a, undefined);
    await view.toggleJobLog("b");
    assert.equal(view.jobLog, null); assert.equal(view.jobLogErrors.b, undefined);
    """
    )


def test_record_stop_failure_is_sticky_until_dismissal_or_its_own_ack():
    _run_panel_script(
        """
    view.operator = true; view.status.state = "RESETTING";
    view.status.job = {dataset: "take", phase: "ready", phase_token: "ready-1"};
    replies.push("busy"); await view.cmd("record_stop");
    const failed = view.toast;
    assert(failed.includes("record_stop"));
    assert.equal(view.toastSticky, true);
    assert(!timers.some(t => t.ms === 5000));
    view.showToast("passing", {kind: "success"}); assert.equal(view.toast, failed);
    assert(view.log.some(e => e.text.includes("record_stop")));
    replies.push("ack"); await view.cmd("record_stop");
    assert.equal(view.toast, T.recordStopAccepted);
    assert.equal(view.toastKind, "success"); assert.equal(view.toastSticky, false);
    const timer = timers.find(t => t.ms === 5000);
    assert(timer); timer.fn(); assert.equal(view.toast, "");
    globalThis.fetch = async () => { throw new Error("offline"); };
    view.waitForCommandResult = async () => null;
    await view.cmd("record_stop");
    assert(view.toast.includes(T.cmdUnknown));
    assert.equal(view.toastSticky, true); view.dismissToast(); assert.equal(view.toast, "");
    """
    )


def test_critical_toast_queue_priority_preserves_independent_failures():
    _run_panel_script(
        """
    const fail = cmd => view.addLog({type: "error", cmd, code: "net", message: "down"});
    for (const order of [["record_stop", "stop", "estop"], ["estop", "stop", "record_stop"]]) {
      for (const cmd of order) fail(cmd);
      assert.equal(view.toastSource, "estop");
      fail("record_stop"); assert.equal(view.toastSource, "estop");
      view.dismissToastFrom("stop"); assert.equal(view.toastSource, "estop");
      view.dismissToast(); assert.equal(view.toastSource, "record_stop");
      assert.equal(view.toastCount, 2);
      fail("stop"); assert.equal(view.toastSource, "stop");
      view.dismissToastFrom("stop"); assert.equal(view.toastSource, "record_stop");
      view.dismissToast(); assert.equal(view.toast, "");
    }
    """
    )


def test_confirmed_estop_removes_both_motion_failures_from_the_queue():
    _run_panel_script(
        """
    for (const source of ["record_stop", "stop", "estop"]) {
      view.showToast(source, {sticky: true, source});
    }
    replies.push("ack"); await view.estop();
    assert.equal(view.estopState, "confirmed");
    assert.equal(view.toastSource, "record_stop");
    assert.equal(view.criticalToasts.stop, undefined);
    assert.equal(view.criticalToasts.estop, undefined);
    view.dismissToast(); assert.equal(view.toast, "");
    """
    )


def test_live_confirm_key_skips_the_append_explanation():
    _run_panel_script(
        _FAKE_DOM
        + """
    view.hiddenBox = el("append-explanation", {getAttribute: () => null});
    view.shownBox = el("stop-confirm", {getAttribute: () => "stop"});
    assert.equal(view.visibleConfirm("stop").name, "stop-confirm");
    """
    )


def test_critical_status_and_connections_are_announced_once_per_transition():
    _run_panel_script(
        """
    const status = (state, extra = {}) => view.observeStatusEvents({state, ...extra});
    status("IDLE"); status("IDLE", {hz: 60});
    assert.equal(view.politeAnnouncements.length, 1);
    assert.equal(view.politeAnnouncements[0].text, T.connectionReady);
    assert.equal(view.criticalAnnouncements.length, 0);
    status("ESTOP", {hz: 59}); status("ESTOP", {hz: 60});
    assert.equal(view.criticalAnnouncements.length, 1);
    assert.equal(view.criticalAnnouncements[0].text, T.estopActive);
    status("ERROR", {failure_hint: "save_failed", message: "dataset error"});
    status("ERROR", {failure_hint: "save_failed", message: "dataset error; elapsed 1.5"});
    assert.equal(view.criticalAnnouncements.length, 2);
    assert(view.criticalAnnouncements[1].text.includes("dataset error"));
    status("ERROR", {failure_hint: "link_lost", worker_stale: true, message: "1 s"});
    assert.equal(view.criticalAnnouncements.length, 4); // changed cause and stale worker event
    status("ERROR", {failure_hint: "link_lost", worker_stale: true, message: "2 s"});
    assert.equal(view.criticalAnnouncements.length, 4);
    view.observeConnection(false); view.observeConnection(false);
    assert.equal(view.politeAnnouncements.length, 2);
    assert.equal(view.politeAnnouncements[1].text, T.connLost);
    status("ERROR", {failure_hint: "link_lost", worker_stale: true});
    assert.equal(view.politeAnnouncements.length, 3);
    assert.equal(view.politeAnnouncements[2].text, T.connectionRestored);
    assert.equal(view.criticalAnnouncements.length, 4); // unchanged critical state on reconnect
    status("IDLE"); status("ESTOP");
    assert.equal(view.criticalAnnouncements.length, 5);
    assert.equal(view.criticalAnnouncements[4].text, T.estopActive);
    """
    )


def test_toast_repeat_counter_and_restored_critical_queue_do_not_repeat_announcement():
    _run_panel_script(
        """
    const fail = cmd => view.addLog({type: "error", cmd, code: "net", message: "down"});
    fail("connect"); fail("connect"); fail("connect");
    assert.equal(view.toastCount, 3);
    assert.equal(view.politeAnnouncements.length, 1);
    fail("record_stop"); fail("record_stop");
    assert.equal(view.criticalAnnouncements.length, 1);
    fail("estop"); fail("stop");
    assert.equal(view.criticalAnnouncements.length, 2); // queued stop has not been shown yet
    view.dismissToast();
    assert.equal(view.toastSource, "stop"); assert.equal(view.criticalAnnouncements.length, 3);
    view.dismissToast();
    assert.equal(view.toastSource, "record_stop");
    assert.equal(view.criticalAnnouncements.length, 3);
    view.dismissToast(); fail("record_stop");
    assert.equal(view.criticalAnnouncements.length, 4); // a new failure after dismissal
    """
    )


def test_a_camera_discard_is_announced_only_from_the_agents_actual_discard_message():
    _run_panel_script(
        """
    const status = (message, phase = "ready") => view.observeStatusEvents({state: "RESETTING",
      cameras: {wrist: {ready: false}}, job: {dataset: "take", phase}, message});
    status("Camera 'wrist' sends no frames: check the cable, then disconnect and connect again.");
    assert.equal(view.criticalAnnouncements.length, 0);
    const advice = " Reconnect the camera, then record it again.";
    const note = "Camera 'wrist' lost: episode 12 was discarded." + advice;
    status("follower voltage low; " + note);
    assert.equal(view.criticalAnnouncements.length, 1);
    assert.equal(view.criticalAnnouncements[0].text, note);
    assert.equal(view.log[0].text, note);
    status("follower voltage is 11 V; " + note); status(note); status(""); status(note);
    assert.equal(view.criticalAnnouncements.length, 1);
    status(note, "recording"); // stale warning as the new take begins
    assert.equal(view.criticalAnnouncements.length, 1);
    status("", "recording"); status(note); // actual loss of the retried take
    assert.equal(view.criticalAnnouncements.length, 2);
    const multi = "Cameras front, wrist lost: episode 13 was discarded." + advice;
    status(multi); assert.equal(view.criticalAnnouncements[2].text, multi);
    const unnamed = "Camera lost: episode 14 was discarded." + advice;
    status(unnamed); assert.equal(view.criticalAnnouncements[3].text, unnamed);
    assert.equal(view.log.filter(e => e.text === note).length, 2);
    """
    )


def test_space_on_text_inputs_keeps_typing_and_other_controls_still_estop():
    _run_panel_script(
        """
    let stops = 0, prevented = 0;
    view.estop = () => { stops++; };
    const press = (target) => view.onKey({code: "Space", target,
      preventDefault: () => { prevented++; }});
    for (const target of [{tagName:"INPUT", type:"text"}, {tagName:"INPUT", type:"number"},
      {tagName:"TEXTAREA"}, {isContentEditable: true}]) press(target);
    assert.equal(stops, 0); assert.equal(prevented, 0);
    for (const target of [{tagName:"BUTTON"}, {tagName:"SELECT"},
      {tagName:"INPUT", type:"checkbox"}, {tagName:"BODY"}]) press(target);
    assert.equal(stops, 4); assert.equal(prevented, 4);
    """
    )


def test_doctor_panel_reads_cache_then_runs_checks_on_explicit_click():
    _run_panel_script(
        """
    const requests = [];
    const report = {ok: false, failed: 1, warnings: 0, checks: [
      {id: "port", status: "fail", name: "Follower port", detail: "missing", fix: "Plug in USB"}
    ]};
    let response = {report: null, age_s: null, retry_after_s: 0, error: null};
    globalThis.fetch = async (url, options) => {
      requests.push([url, options.method]);
      return {ok: true, json: async () => response};
    };
    await view.loadDoctor();
    assert.equal(view.doctorReport, null);
    assert.deepEqual(requests, [["/api/doctor", "GET"]]);
    response = {report, age_s: 0, retry_after_s: 30, error: null};
    await view.loadDoctor(true);
    assert.equal(view.doctorReport.checks[0].fix, "Plug in USB");
    assert(view.doctorCheckedAt); assert(view.doctorCooldown);
    await view.loadDoctor(true); assert.equal(requests.length, 2);
    timers.find(t => t.ms === 30000).fn();
    assert.equal(view.doctorCooldown, false);
    globalThis.fetch = async () => ({ok: false, status: 404});
    await view.loadDoctor(); assert(view.doctorUnavailable);
    assert.equal(view.doctorReport, null);
    """
    )
    html = panel_page.html()
    assert 'x-text="check.fix"' in html
    assert 'x-html="check.fix"' not in html
    assert '@click="loadDoctor(true)"' in html
    router = (STATIC / "js/router.js").read_text(encoding="utf-8")
    assert "this.loadDoctor();" in router
    assert "this.loadDoctor(true)" not in router


def test_setup_is_a_modal_with_its_own_safety_and_control_actions():
    html = panel_page.html()
    js = panel_js()
    assert 'role="dialog" aria-modal="true"' in html
    assert ":inert=\"setupMode() ? '' : null\"" in html
    modal = html[html.index('class="setup-overlay"') :]
    assert '@click="estop()"' in modal
    assert "changeControl('take')" in modal
    assert 'x-text="T.setup.estopCarry"' in modal
    assert "cmd('estop_reset')" not in modal
    assert "setup.saved.next" not in html
    assert "Stop this setup with Ctrl-C" not in js
    assert 'x-text="T.setup.rerun"' in html
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    assert ".setup-modal-title .pagetitle { display: block; }" in css


def test_config_refresh_is_deduplicated_and_delayed_generation_is_discarded():
    _run_panel_script(
        """
    const requests = [];
    globalThis.fetch = (url) => new Promise(resolve => requests.push({ url, resolve }));
    view.enterSetup = () => { throw new Error("stale setup must not enter"); };
    view.route = () => {};
    view.status = { mode: "setup", generation: 1 };
    const old = view.loadConfig();
    const duplicate = view.loadConfig();
    assert.equal(requests.length, 1);
    await duplicate;
    view.status = { mode: "run", generation: 2 };
    const current = view.loadConfig();
    assert.equal(requests.length, 2);
    requests[1].resolve({ ok: true, json: async () =>
      ({ mode: "run", generation: 2, name: "bench" }) });
    await current;
    requests[0].resolve({ ok: true, json: async () =>
      ({ mode: "setup", generation: 1, setup: true }) });
    await old;
    assert.equal(view.cfg.generation, 2);
    assert.equal(view.cfg.name, "bench");
    await view.loadConfig();
    assert.equal(requests.length, 2);
    """
    )


def test_setup_reload_prefills_current_device_and_save_returns_to_control():
    _run_panel_script(
        """
    globalThis.location = { hash: "#/settings" };
    view.page = "settings";
    view.operator = true;
    view.connected = true;
    view.status = { mode: "setup", generation: 2, state: "DISCONNECTED" };
    view.cfg = { mode: "setup", setup: true, generation: 2, setup_cancel: true,
      setup_profile: { name: "bench", robot: { id: "f" }, teleop: { id: "l" },
        cameras: { wrist: { path: "mock", width: 320, height: 240, fps: 15 } } } };
    view.setupRefreshPorts = async () => { view.setup.roles = { follower: {}, leader: {} }; };
    view.setupLoadCameras = async () => {};
    view.setupLoadCalibration = async () => {};
    await view.enterSetup();
    assert.equal(view.setup.mode, "update");
    assert.equal(view.setup.updateName, "bench");
    assert.equal(view.setup.followerId, "f");
    assert.equal(view.setup.leaderId, "l");
    assert.equal(view.setup.drafts[0].name, "wrist");
    assert.equal(location.hash, "#/setup");
    const calls = [];
    view.setupApi = async (method, path, body) => {
      calls.push([method, path, body]); return { ok: true };
    };
    await view.setupSave();
    assert.equal(calls[0][2].name, "bench");
    assert.equal(calls[0][2].update, true);
    view.cfg = { mode: "run", generation: 3 };
    view.status = { mode: "run", generation: 3, state: "DISCONNECTED" };
    view.leaveSetup();
    assert.equal(location.hash, "#/control");
    assert(view.setupConnectHint);
    assert.equal(view.toastKind, "success");
    """
    )


def test_modal_tab_trap_and_space_escape_rules():
    _run_panel_script(
        _FAKE_DOM
        + """
    view.cfg = { mode: "setup", setup: true, generation: 1, setup_cancel: false };
    view.status = { mode: "setup", generation: 1, state: "DISCONNECTED" };
    view.connected = true;
    view.operator = true;
    const first = el("estop", { tagName: "BUTTON", matches: () => false });
    const last = el("save", { tagName: "BUTTON", matches: () => false });
    const input = el("input", { tagName: "INPUT", type: "text", matches: () => false });
    const dialog = el("dialog", { querySelectorAll: () => [first, input, last],
      contains: (e) => [first, input, last].includes(e) });
    document.querySelector = () => dialog;
    let stops = 0, cancels = 0;
    view.estop = () => stops++;
    view.setupCancel = () => cancels++;
    function key(key, target, shiftKey = false) {
      document.activeElement = target;
      view.onKey({ key, code: key === " " ? "Space" : key, target, shiftKey, preventDefault() {} });
    }
    key("Tab", last);
    assert.equal(document.activeElement, first);
    key("Tab", first, true);
    assert.equal(document.activeElement, last);
    key(" ", input);
    assert.equal(stops, 0);
    key(" ", last);
    assert.equal(stops, 1);
    key("Escape", input);
    assert.equal(cancels, 0);
    view.cfg.setup_cancel = true;
    key("Escape", input);
    assert.equal(cancels, 1);
    """
    )


def test_cancel_rerun_returns_to_the_settings_page_without_a_saved_notice():
    _run_panel_script(
        """
    globalThis.location = { hash: "#/settings" };
    view.page = "settings";
    view.connected = view.operator = true;
    view.status = { mode: "setup", generation: 6, state: "DISCONNECTED" };
    view.cfg = { mode: "setup", generation: 6, setup: true, setup_cancel: true };
    view.setupRefreshPorts = async () => {};
    view.setupLoadCameras = async () => {};
    view.setupLoadCalibration = async () => {};
    await view.enterSetup();
    assert(view.setupCanCancel());
    const calls = [];
    view.setupApi = async (method, path) => { calls.push(path); return { ok: true }; };
    await view.setupCancel();
    assert.equal(calls[0], "/api/setup/cancel");
    view.cfg = { mode: "run", generation: 7 };
    view.status = { mode: "run", generation: 7, state: "DISCONNECTED" };
    view.leaveSetup();
    assert.equal(location.hash, "#/settings");
    assert(!view.setupConnectHint);
    assert.equal(view.toast, "");
    """
    )


def test_rerun_setup_explains_why_it_is_unavailable():
    _run_panel_script(
        """
    view.connected = view.operator = true;
    view.status = { mode: "run", state: "IDLE", generation: 1 };
    assert.equal(view.rerunSetupReason(), T.setup.disconnectFirst);
    view.status.state = "DISCONNECTED";
    view.status.job = { dataset: "open" };
    assert.equal(view.rerunSetupReason(), T.setup.finishRecording);
    view.status.job = {};
    view.operator = false;
    assert.equal(view.rerunSetupReason(), T.setup.needControl);
    view.operator = true;
    const calls = [];
    view.setupApi = async (method, path) => {
      calls.push(path); return { ok: false, error: "Job running" };
    };
    assert.equal(view.rerunSetupReason(), "");
    await view.setupBegin(null);
    assert.equal(calls[0], "/api/setup/begin");
    assert.equal(view.setupBeginError, "Job running");
    """
    )


def test_pairing_link_takes_only_a_port_for_the_device_list():
    _run_panel_script(
        """
    assert.deepEqual(parsePairing("#pair=abc"), { ticket: "abc", launcher: null });
    assert.deepEqual(parsePairing("#pair=abc&launcher=8790"), { ticket: "abc", launcher: 8790 });
    for (const bad of ["0", "65536", "-1", "80.5", "1e3", " 80", "evil.example", "127.0.0.1:80",
      "/evil.example", "80/../x", "%38%30", ""]) {
      assert.equal(parsePairing("#pair=abc&launcher=" + bad).launcher, null, bad);
    }
    assert.equal(parsePairing("#/settings").ticket, null);
    """
    )


def test_change_device_goes_back_to_the_list_only_with_the_arms_disconnected():
    _run_panel_script(
        """
    const went = [];
    globalThis.location = { hash: "#/settings", assign: (url) => went.push(url) };
    view.connected = view.statusReady = view.operator = true;
    view.status = { mode: "run", state: "TELEOP", generation: 1 };
    view.launcherPort = 8790;
    assert.equal(view.changeDeviceReason(), T.disconnectToChange);
    view.changeDevice();
    assert.equal(went.length, 0);
    view.status.state = "DISCONNECTED";
    view.status.transitioning = true;
    assert.equal(view.changeDeviceReason(), T.setup.waitTransition);
    view.status.transitioning = false;
    assert.equal(view.changeDeviceReason(), "");
    view.changeDevice();
    assert.equal(went[0], "http://127.0.0.1:8790/");
    view.connected = false;  // the agent is gone: the list is the way back
    view.status.state = "TELEOP";
    assert.equal(view.changeDeviceReason(), "");
    view.launcherPort = null;  // opened some other way: the page shows the command instead
    view.changeDevice();
    assert.equal(went.length, 1);
    """
    )
    html = panel_page.html()
    assert html.count('@click="changeDevice()"') == 2  # Settings and the first-setup window
    assert 'x-text="T.chooseCommand"' in html


def test_the_device_list_port_survives_a_reload():
    _run_panel_script(
        """
    const kept = {};
    globalThis.sessionStorage = { getItem: (k) => kept[k] ?? null,
      setItem: (k, v) => { kept[k] = String(v); } };
    globalThis.history = { replaceState() {} };
    globalThis.fetch = async () => ({ ok: true, json: async () => ({ tab: "t", proof: "p" }) });
    globalThis.location = { hash: "#pair=abc&launcher=8790", pathname: "/" };
    await view.startPanelSession();
    assert.equal(view.launcherPort, 8790);
    view.launcherPort = null;
    globalThis.location = { hash: "#/control", pathname: "/" };
    await view.startPanelSession();
    assert.equal(view.launcherPort, 8790);
    globalThis.location = { hash: "#pair=def", pathname: "/" };  // a link without a list
    await view.startPanelSession();
    assert.equal(view.launcherPort, null);
    """
    )


def test_opening_a_calibration_brings_it_into_view():
    _run_panel_script(
        """
    let shown = 0;
    globalThis.document = {};
    document.querySelector = (q) => q === ".setup-cal" ? { scrollIntoView: () => shown++ } : null;
    view.$nextTick = (fn) => fn();
    view.setupCalShow = () => {};
    view.setupCalOpen("follower");
    assert.equal(shown, 1);
    """
    )
    assert 'class="setup-cal' in panel_page.html()


def test_setup_texts_point_to_the_calibration_on_the_page():
    strings = (STATIC / "js/strings.js").read_text(encoding="utf-8")
    assert "lerobot-calibrate" not in strings


def test_camera_rows_survive_a_camera_list_that_just_became_empty():
    """Alpine re-evaluates a row once more before it removes it."""
    html = panel_page.html()
    assert "status.cameras[key]." not in html


def test_unchanged_watchers_do_not_steal_focus_from_setup_or_a_confirm_box():
    """Alpine's $watch(getter, cb) fires whenever a read dependency changes, even if the getter
    returns the same value (e.g. 10 Hz status ticks in setup mode, or a dataset list reload).
    Repeating focusFor(key, true, ..., true) stole focus from inputs inside the setup dialog."""
    _run_panel_script(
        _FAKE_DOM
        + """
    const watches = [];
    const deviceInput = el("device-name");
    const setupDialog = el("setup-dialog", {
      contains: (o) => o === setupDialog || o === deviceInput,
    });
    const confirmBtn = el("confirm-button");
    const confirm1 = el("confirm-stop", { getAttribute: () => "stop",
      contains: (o) => o === confirm1 || o === confirmBtn });
    const confirm2 = el("confirm-disconnect", { getAttribute: () => "disconnect" });
    view.shownBox = confirm1;
    document.querySelector = (selector) => {
      if (selector === ".setup-dialog") return setupDialog;
      if (selector === ".pagetitle") return view.heading;
      return null;
    };
    globalThis.window = { addEventListener() {} };
    globalThis.requestAnimationFrame = (fn) => {};
    view.startPanelSession = async () => false;
    view.$watch = (getter, cb) => watches.push({ getter, cb });
    await view.init();

    // Order in panel.init(): tabTitle, estopState, setupMode, confirmKey.
    const [, , setupWatch, confirmWatch] = watches;

    // 1. Setup opens: focus moves into .setup-dialog. User clicks Device name input.
    //    Next 10 Hz status tick re-fires setupMode() with (true, true): focus must stay on input.
    setupWatch.cb(true, false);
    assert.equal(document.activeElement.name, "setup-dialog");
    deviceInput.focus();
    setupWatch.cb(true, true);
    assert.equal(document.activeElement.name, "device-name");

    // 2. Confirm opens: user focuses a button inside it. Same key re-firing keeps focus on button;
    //    switching to a different confirm box moves focus to the new box.
    confirmWatch.cb("stop", "");
    assert.equal(document.activeElement.name, "confirm-stop");
    confirmBtn.focus();
    confirmWatch.cb("stop", "stop");
    assert.equal(document.activeElement.name, "confirm-button");
    view.shownBox = confirm2;
    confirmWatch.cb("disconnect", "stop");
    assert.equal(document.activeElement.name, "confirm-disconnect");
    """
    )


def test_settings_hub_account_card():
    html = panel_page.html().split('class="pagebody settings-page"')[1]
    assert "hubAccount.computer" in html and "hubAccount.orgs" in html
    assert "loadHub(true)" in html and "hubAccount.checked_at" in html
    assert "token_source" in html and 'type="password"' not in html


def test_transfer_review_shows_account_visibility_and_changed_files():
    html = panel_page.html()
    for field in ("account", "visibility", "remote_status", "changed_same_size"):
        assert f"transferReview.plan.{field}" in html


def test_dataset_revision_badges_and_hub_check():
    html = panel_page.html()
    assert "d.revisionStatus" in html and "checkHub(d)" in html
    _run_panel_script("""
    view.datasets=[{dataset_id:"one",name:"demo",revision_status:"uploaded",hub_state:{state:"unreachable",checked_at:"2026-12-22T14:20:00"}}];
    const row=view.datasetRows()[0];
    assert.equal(row.revisionStatus,"Uploaded revision");
    assert.ok(row.hubCheck.includes("Could not check"));
    view.operator=true;
    replies.push("down");
    await view.checkHub(row);
    assert.ok(view.datasetError("one","hub"));
    assert.ok(!view.hubPending.one);
    assert.equal(view.datasetRows()[0].hubCheck, "");
    const verified = {state:"hub_verified",checked_at:"2026-12-22T14:23:00"};
    fetch = async () => ({ok:true, json:async () => verified});
    await view.checkHub(row);
    assert.ok(view.datasetRows()[0].hubCheck.includes("Verified on Hub"));
    assert.equal(view.datasetError("one","hub"), "");
    """)


def test_the_uploaded_commit_is_shown_and_copied():
    html = panel_page.html()
    assert "copyRevision('dataset:' + d.id, d.revision)" in html
    assert "copyRevision('job:' + j.id, j.revision)" in html
    _run_panel_script("""
    const oid = "0a49c94d8299d45302c30cee138d04bb3e2d0558";
    view.datasets = [{dataset_id:"one",name:"demo",hub_revision:oid},{dataset_id:"two",name:"b"}];
    assert.equal(view.datasetRows()[0].revision, oid);
    assert.equal(view.datasetRows()[1].revision, "");
    view.jobs = [
      {id:"j1",kind:"hub_push",state:"done",created_at:"2026-12-22T01:56:00",revision:oid},
      {id:"j2",kind:"sleep",state:"done",created_at:"2026-12-22T01:56:00"}];
    assert.equal(view.jobRows()[0].revision, oid);
    assert.equal(view.jobRows()[1].revision, "");
    assert.equal(view.revisionText("job:j1", oid), "0a49c94");

    // no clipboard (a page that is not on localhost or https): show the whole ID to select
    await view.copyRevision("job:j1", oid);
    assert.equal(view.revisionText("job:j1", oid), oid);
    assert.equal(view.revisionText("dataset:one", oid), "0a49c94");

    let text = "";
    globalThis.navigator = {clipboard: {writeText: async (value) => { text = value; }}};
    await view.copyRevision("dataset:one", oid);
    assert.equal(text, oid);
    assert.equal(view.copyLabel("dataset:one"), "Copied");
    assert.equal(view.copyLabel("job:j1"), "Copy");
    timers.at(-1).fn();
    assert.equal(view.copyLabel("dataset:one"), "Copy");
    """)


def test_an_upload_refusal_shows_its_real_reason():
    html = panel_page.html()
    assert "<code x-text=\"revisionText('dataset:'" in html
    _run_panel_script("""
    let answer;
    globalThis.fetch = async () => ({ ok: false, status: 409, json: async () => answer });
    let reviewed = 0;
    const review = async () => { reviewed++; return "review"; };
    const row = {id: "a", name: "a"};
    const why = "finish the recording first";
    answer = { ok: false, error: why };
    assert.equal(await view.submitJob("hub_push", row, {}, review), why);
    assert.equal(reviewed, 0);
    answer = { ok: false, error: "The account or destination changed", review: true };
    assert.equal(await view.submitJob("hub_push", row, {}, review), "review");
    """)


def test_record_motion_feedback_names_still_joints():
    _run_panel_script("""
      view.status.job = { last_episode: { index: 1, frames: 30, dup_frames: 0, timing_ok: true,
        still_joints: ["gripper.pos", "wrist_roll.pos"] } };
      assert.ok(view.lastEpisodeText().includes("reused camera frames · The gripper never moved"));
      assert.ok(view.lastEpisodeText().includes("The gripper never moved in this episode."));
      assert.ok(view.lastEpisodeText().includes("wrist roll"));
      view.status.job.last_episode.still_joints = [];
      assert.equal(view.lastEpisodeText(), "Episode 2 saved: 30 frames, 0 reused camera frames");
    """)


def test_only_arm_or_gripper_still_motion_is_a_warning():
    binding = re.search(r'x-show="lastEpisodeText\(\)" :class="([^"]+)"', panel_page.html())
    assert binding
    _run_panel_script(
        f"""
      const job = () => view.job();
      const lastEpisodeMotion = () => view.lastEpisodeMotion();
      const flags = () => ({binding.group(1)});
      view.status.job = {{ last_episode: {{ timing_ok: true, still_joints: ["wrist_roll.pos"] }} }};
      assert.equal(Boolean(flags().late), false, "a still wrist is informational");
      view.status.job.last_episode.still_joints = ["gripper.pos"];
      assert.equal(Boolean(flags().late), true);
      view.status.job.last_episode.still_joints = ["shoulder_pan.pos", "shoulder_lift.pos",
        "elbow_flex.pos", "wrist_flex.pos", "wrist_roll.pos"];
      assert.equal(Boolean(flags().late), true);
      view.status.job.last_episode.still_joints = [];
      assert.equal(Boolean(flags().late), false);
      delete view.status.job.last_episode.still_joints;
      assert.equal(Boolean(flags().late), false);
      view.status.job.last_episode.timing_ok = false;
      assert.equal(flags().bad, true);
    """
    )


def test_sim_switch_reasons_follow_the_live_status():
    _run_panel_script(
        """
      view.connected = view.statusReady = view.operator = true;
      view.status = { mode: "run", generation: 1, state: "DISCONNECTED", sim: false };
      view.cfg = {
        mode: "run", generation: 1, sim: false,
        sim_switch_available: false, sim_switch: "no real arm",
      };
      assert.equal(view.simSwitchShown(), false);

      view.cfg = {
        mode: "run", generation: 1, sim: false,
        sim_switch_available: true, sim_switch: null,
      };
      assert.equal(view.simSwitchShown(), true);
      assert.equal(view.simSwitchEnabled(), true);
      assert.equal(view.simSwitchReason(), "");

      view.status.state = "IDLE";
      assert.equal(view.simSwitchEnabled(), false);
      assert.equal(view.simSwitchReason(), T.simSwitchDisconnect);

      view.status.state = "ESTOP";
      assert.equal(view.simSwitchEnabled(), false);
      assert.equal(view.simSwitchReason(), T.unlockFirst);

      // Reconnecting -> DISCONNECTED without reloading cfg must re-enable switcher
      view.status.state = "DISCONNECTED";
      assert.equal(view.simSwitchEnabled(), true);
      assert.equal(view.simSwitchReason(), "");

      view.operator = false;
      assert.equal(view.simSwitchEnabled(), false);

      view.operator = true;
      view.simSwitching = true;
      assert.equal(view.simSwitchEnabled(), false);
      assert.equal(view.simSwitchReason(), T.switching);
    """
    )


def test_a_tab_in_the_background_lets_go_of_the_camera():
    """Each stream takes one of the browser's six connections, which E-STOP needs too."""
    _run_panel_script(
        """
    const img = { src: "", removeAttribute() { this.src = ""; } };
    Object.assign(view, { $refs: { cam: img }, connected: true, paired: false, page: "control",
      cameraShown: () => true, setupMode: () => false });
    view.status = { state: "IDLE", camera: { preview: "normal" } };
    document.hidden = false;
    view.syncCamera();
    assert(img.src.startsWith("/api/camera.mjpg"));
    document.hidden = true;
    view.tabShown();
    assert.equal(img.src, "", "let go at once");
    view.syncCamera();
    assert.equal(img.src, "", "a status message does not bring it back");
    document.hidden = false;
    view.tabShown();
    assert(img.src.startsWith("/api/camera.mjpg"), "back when the tab is shown");
    """
    )
