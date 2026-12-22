"""Diagnostic summaries and hash navigation use existing panel measurements."""

from tests import panel_page
from tests.test_web_static import _run_panel_script

FRESH = """
    view.connected = true;
    view.status.state = "IDLE";
    diagnosticClock.snapshot = view.diagnosticNow = 2000;
"""


def test_summary_is_unknown_without_fresh_data():
    _run_panel_script(
        FRESH
        + """
    assert.equal(view.diagnosticSummary().level, "ok");
    for (const flag of ["connected", "statusReady"]) {
      view[flag] = false;
      assert.equal(view.diagnosticSummary().level, "unknown");
      view[flag] = true;
    }
    view.status.worker_stale = true;
    assert.equal(view.diagnosticSummary().level, "unknown");
    view.status.worker_stale = false;
    view.diagnosticNow += STATUS_TIMEOUT_MS + 1;
    assert.equal(view.diagnosticSummary().level, "unknown");
    view.diagnosticNow = 2000;
    view.status.health_samples = {leader: {live: false}};
    assert.equal(view.diagnosticSummary().level, "unknown");
    view.status.state = "DISCONNECTED";
    assert.match(view.diagnosticSummary().items[0].text, /Connect the arms/);
    """
    )


def test_summary_names_the_silent_camera():
    _run_panel_script(
        FRESH
        + """
    view.status.cameras = {front: {ready: true}, wrist: {ready: false}};
    assert.equal(view.diagnosticSummary().level, "warn");
    view.status.cameras.wrist.problem = "no frames";
    const summary = view.diagnosticSummary();
    assert.equal(summary.level, "danger");
    assert.equal(summary.items[0].tab, "cameras");
    assert.match(summary.items[0].text, /wrist/);
    view.status.cameras.wrist = {ready: true};
    assert.equal(view.diagnosticSummary().level, "ok");
    """
    )


def test_summary_uses_the_configured_limits():
    _run_panel_script(
        FRESH
        + """
    view.cfg = {temperature_c:{warn:39,stop:42},voltage_v:{leader:{warn:9,stop:8}}};
    view.status = {state:"IDLE",temp_c:{leader:{joint:39}}};
    assert.equal(view.diagnosticSummary().level, "warn");
    view.status = {state:"IDLE",temp_c:{leader:{joint:42}}};
    assert.equal(view.diagnosticSummary().level, "danger");
    view.status = {state:"IDLE",voltage_v:{leader:8}};
    assert.equal(view.diagnosticSummary().level, "danger");
    view.status = {state:"IDLE",calibration:{leader:{match:false}}};
    assert.equal(view.diagnosticSummary().level, "danger");
    view.status = {state:"IDLE"};
    view.doctorReport = {warnings:1,failed:0};
    view.doctorCheckedAt = "12:45";
    assert.equal(view.diagnosticSummary().level, "warn");
    assert.match(view.diagnosticSummary().items[0].text, /12:45/);
    """
    )


def test_estop_is_never_shown_as_fine():
    _run_panel_script(
        FRESH
        + """
    for (const state of ["ERROR","ESTOP"]) {
      view.status = {state};
      assert.equal(view.diagnosticSummary().level, "danger");
    }
    view.status = {state:"IDLE",failure_hint:"save_failed"};
    assert.equal(view.diagnosticSummary().items[0].tab, "computer");
    """
    )


def test_every_old_measurement_is_in_one_tab():
    _run_panel_script("""
    view.status.cameras = {front: {ready:true}};
    const expected = {
      loop:["hz","estop_latency_ms","tick_p99_ms","tick_jitter_p99_ms","max_tick_late_ms",
            "suspicious_readings","connect_jump_raw"],
      cameras:["camera:front:age","camera:front:preview","camera:front:fps","camera:front:ready",
        "camera:front:configured","camera_wait_max_ms","camera_dup_frames","camera_drops"],
      computer:["cpu_agent_pct","cpu_total_pct","cpu_cores","temp_c","disk_free_gb"],
      connection:["ws","rtt","rttAge","messageAge","clients"],
    };
    for (const [tab,keys] of Object.entries(expected)) {
      view.diagnosticTab = tab;
      assert.deepEqual(view.visibleDiagnosticSections().flatMap(s=>s.rows.map(r=>r.key)),keys);
    }
    """)


def test_calibration_write_still_asks():
    html = panel_page.html()
    assert '@click="askCalibWrite(b.arm)"' in html
    assert '@click="confirmCalibWrite()"' in html
    _run_panel_script("""
    const commands = [];
    view.cmd = (name,args) => commands.push([name,args.arm]);
    view.askCalibWrite("leader");
    assert.equal(commands.length,0);
    view.confirmCalibWrite();
    assert.deepEqual(commands,[["calib_write","leader"]]);
    """)


def test_installation_checks_moved_from_settings():
    html = panel_page.html()
    assert (
        "doctor-panel"
        in html.split('class="pagebody diagnostics-page"')[1].split(
            'class="pagebody settings-page"'
        )[0]
    )
    assert "doctor-panel" not in html.split('class="pagebody settings-page"')[1]
    _run_panel_script("""
    globalThis.location = {hash:"#/settings"};
    view.$refs={};
    let reads=0;
    view.loadDoctor=()=>reads++;
    view.route(); assert.equal(reads,0);
    location.hash="#/diagnostics/arms";view.route();
    location.hash="#/diagnostics/computer";view.route();
    assert.equal(reads,1);
    """)


def test_old_health_link_opens_arms():
    _run_panel_script("""
    globalThis.location = {hash:"#/health"};
    globalThis.history = {replaceState: (a, b, url) => { location.hash = url; }};
    view.$refs={};
    for (const hash of ["#/health","#/diagnostics","#/diagnostics/invalid"]) {
      view.diagnosticTab="loop"; location.hash=hash; view.route();
      assert.equal(view.diagnosticTab,"arms");
    }
    """)


def test_hidden_tab_draws_nothing():
    _run_panel_script("""
    view.page="diagnostics";diagnosticOwner=view;
    diagnosticHistory.add(1000,{hz:60,"leader:voltage":11,rtt:12});
    view.diagnosticTab="loop";renderDiagnostics(1000);
    assert.deepEqual(Object.keys(view.diagnosticPaths),["hz"]);
    view.diagnosticTab="arms";renderDiagnostics(2000);
    assert.deepEqual(Object.keys(view.diagnosticPaths),["leader:voltage"]);
    view.diagnosticTab="log";renderDiagnostics(3000);
    assert.deepEqual(Object.keys(view.diagnosticPaths),[]);
    assert.equal(diagnosticHistory.window(3000).at(-3).hz,60);
    """)


def test_log_filter_keeps_all_events():
    _run_panel_script("""
    view.log=[{kind:"info"},{kind:"error"},{kind:"ack"}];
    view.diagnosticErrors=true;
    assert.deepEqual(view.diagnosticLog(),[{kind:"error"}]);
    view.diagnosticErrors=false;
    assert.equal(view.diagnosticLog().length,3);
    """)


def test_an_unknown_state_or_transition_is_not_healthy():
    _run_panel_script(
        FRESH
        + """
    view.status = {};
    assert.equal(view.diagnosticSummary().level, "unknown");
    view.status = {state:"IDLE",transitioning:true};
    assert.equal(view.diagnosticSummary().level, "unknown");
    """
    )


def test_diagnostics_keeps_recording_shortcuts():
    _run_panel_script("""
    view.page = "diagnostics";
    view.recordingActive = () => true;
    const calls = [];
    view.recordNext = () => calls.push("next");
    view.askRerecord = () => calls.push("redo");
    view.askStop = () => calls.push("stop");
    view.estop = () => calls.push("estop");
    for (const tagName of ["BODY","A"]) {
      for (const key of ["Enter","ArrowRight","ArrowLeft","Escape","Space"]) {
        view.onKey({key,code:key,target:{tagName,closest:()=>null},preventDefault(){}});
      }
    }
    assert.deepEqual(calls,["next","next","redo","stop","estop","next","redo","stop","estop"]);
    """)


def test_fault_links_name_the_affected_tab():
    _run_panel_script(
        FRESH
        + """
    for (const [hint,tab] of Object.entries({overtemp:"arms",undervolt:"arms",calib_mismatch:"arms",
        port_swap:"arms",save_failed:"computer",link_lost:"connection"})) {
      view.status = {state:"ERROR",failure_hint:hint};
      assert.equal(view.diagnosticIssueTab(),tab);
      assert.equal(view.diagnosticSummary().items[0].tab,tab);
    }
    view.status = {state:"IDLE",camera:{problem:"stalled"}};
    assert.equal(view.diagnosticIssueTab(),"cameras");
    assert.equal(view.diagnosticSummary().level,"danger");
    """
    )


def test_primary_camera_failure_has_one_issue_even_when_unready():
    _run_panel_script(
        FRESH
        + """
    view.status.camera = {problem:"stalled"};
    view.status.cameras = {front:{primary:true,ready:false}};
    assert.deepEqual(view.diagnosticSummary().items,
      [{text:"Camera front sends no frames",tab:"cameras"}]);
    view.status.camera = {};
    view.status.cameras.front.ready = true;
    assert.equal(view.diagnosticSummary().level,"ok");
    """
    )


def test_missing_snapshot_does_not_claim_a_time():
    _run_panel_script("assert.equal(view.diagnosticSnapshotText(), T.diagnostics.unknown);")
