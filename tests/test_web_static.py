"""Static-page regression checks (the page itself is not exercised by a browser in CI)."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "armlab/web/static"


def test_init_is_not_called_twice():
    """Alpine calls ``init()`` itself; ``x-init="init()"`` as well opened two WebSockets (M0 bug).

    The second socket replaced the first one's ping timer, so the server dropped it after 2 s and
    the page flapped between connected and disconnected.
    """
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert re.search(r"\binit\s*\(\)\s*\{", js), "panel() defines init()"
    assert not re.search(r'x-init\s*=\s*"\s*init\(\)', html)


def test_javascript_parses():
    import shutil

    node = shutil.which("node")
    if node is None:
        return  # optional locally; CI runners ship node
    out = subprocess.run([node, "--check", str(STATIC / "app.js")], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


def test_no_cdn_references():
    for name in ("index.html", "app.js", "style.css"):
        text = (STATIC / name).read_text(encoding="utf-8")
        assert not re.search(r"https?://(?!127\.0\.0\.1|localhost)", text), name


def test_m1_features_referenced():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "calib_write" in js
    assert "/api/camera/snapshot.jpg" in js


def test_m3_rest_and_park_referenced():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for name in ("rest_save", "rest_go", "park"):
        assert re.search(rf"""["']{name}["']""", js), name
    assert "/api/stop" in js
    assert re.search(r"""["']disconnect["']\s*,\s*\{\s*park\s*:\s*true\s*\}""", js)


def test_allowed_mirror_parking_has_no_commands():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    block = re.search(r"const\s+ALLOWED\s*=\s*\{(.*?)\};", js, re.S)
    assert block, "ALLOWED table not found"
    parking = re.search(r"\bPARKING\s*:\s*\[([^\]]*)\]", block.group(1))
    assert parking, "PARKING missing from ALLOWED"
    assert parking.group(1).strip() == ""


def test_allowed_mirror_matches_state_table():
    from armlab.state import ALLOWED

    js = (STATIC / "app.js").read_text(encoding="utf-8")
    block = re.search(r"const\s+ALLOWED\s*=\s*\{(.*?)\};", js, re.S).group(1)
    parsed = {
        st: set(re.findall(r"""["'](\w+)["']""", body))
        for st, body in re.findall(r"\b([A-Z]+)\s*:\s*\[([^\]]*)\]", block)
    }
    expected = {s.value: {c.value for c in cmds} for s, cmds in ALLOWED.items()}
    assert parsed == expected


def test_m2_camera_preview_referenced():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "/api/camera.mjpg" in js
    assert re.search(r"""["']preview_set["']""", js)
    # The stream URL is set imperatively on one x-ref'd <img>, never through a reactive :src.
    assert 'x-ref="cam"' in html
    assert not re.search(r":src\s*=", html)
    assert not re.search(r'x-init\s*=\s*"\s*init\(\)', html)


def test_m4_recording_referenced():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    for name in ("record_start", "record_next", "record_rerecord", "record_stop"):
        assert re.search(rf"""["']{name}["']""", js), name
    assert "/api/datasets" in js
    # Client-side dataset name check must agree with the server's.
    assert "^[a-z0-9][a-z0-9_-]{0,63}$" in js


def test_user_paced_recording_referenced():
    js = (STATIC / "app.js").read_text(encoding="utf-8")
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
    js = (STATIC / "app.js").read_text(encoding="utf-8")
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
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
vm.runInContext(`
  const view = panel();
  view.status = { state: "RESETTING", job: { phase: "ready", phase_token: "ready-1" } };
  globalThis.verify = async (assert, sent) => {
    assert.equal(view.recordNext({ detail: 1 }), undefined);
    view.statusReady = true;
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
        [node, "-e", script, str(STATIC / "app.js")], capture_output=True, text=True, timeout=5
    )
    assert out.returncode == 0, out.stderr


def test_heartbeat_does_not_run_on_a_timer():
    """Background tabs throttle timers (Chrome: once a minute); a setInterval ping let the agent
    drop the socket every ~13 s while the panel sat in a hidden tab (Orin run, 10.12.2026)."""
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    assert "setInterval(" not in js
    onmessage = js[js.index("ws.onmessage") : js.index("ws.onclose")]
    assert 'ws.send("ping")' in onmessage
