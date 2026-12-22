"""The Activity page: background jobs, their count in the menu and the notice when one ends."""

import re

import pytest

from tests import panel_page
from tests.test_web_static import _run_panel_script

SETUP = """
    const calls = [];
    let jobs = [], down = false;
    const respond = (body, status = 200) => ({ ok: status < 300, status, json: async () => body });
    fetch = async (url, options = {}) => {
      calls.push([String(url), options.method || "GET"]);
      if (down) throw new Error("offline");
      if (String(url) !== "/api/jobs") return respond({});
      return options.method === "POST" ? respond({ id: "n" }, 202) : respond({ jobs });
    };
    globalThis.location = { hash: "" };
    view.$refs = {};
    view.operator = view.paired = true;
    const settle = async () => { for (let i = 0; i < 40; i++) await null; };
    const go = async (hash) => { location.hash = hash; view.route(); await settle(); };
    const job = (id, state, more) => ({ id, state, kind: "hub_push", dataset: "pick_cube",
      dataset_id: "d1", progress: null, phase: null, message: null, revision: null,
      created_at: "2026-12-22T14:02:00", ...more });
    const reads = () => calls.filter(([url, m]) => url === "/api/jobs" && m === "GET").length;
    const waits = () => timers.splice(0).filter((t) => [2000, 10000].includes(t.ms));
"""


def test_job_rows_for_every_state():
    _run_panel_script(
        SETUP
        + """
    view.jobs = [job("1", "running", { progress: 0.426, phase: "downloading", kind: "import_hub" }),
      job("2", "queued"), job("3", "done", { message: "copied", revision: "a".repeat(40) }),
      job("4", "failed", { message: "episode 3: data or video is missing" }),
      job("5", "lost", { message: "the job process ended unexpectedly" }),
      job("6", "lost", { kind: "delete_episodes" }), job("7", "cancelled", { dataset_id: null })];
    const groups = view.jobGroups();
    assert.equal(groups.map((g) => g.title + " " + g.rows.map((r) => r.id).join()).join(" | "),
      "Running 1 | Waiting 2 | Finished 3,4,5,6,7");
    const row = Object.fromEntries(view.jobRows().map((r) => [r.id, r]));
    assert.equal(row[1].kind, "Add dataset");
    assert.equal(row[1].fraction, 0.42);
    assert.equal(row[1].note, "42% · downloading");
    assert.equal(row[2].note, "");
    Object.assign(view.status, { state: "RECORDING", job: { dataset: "take" } });
    assert.equal(view.jobRows()[1].note, "Starts after the recording");
    assert.equal(row[3].mark + row[4].mark + row[5].mark + row[7].mark, "✓✗✗");
    assert.equal(row[3].href, "#/datasets/id:d1");
    assert.equal(row[7].href, "");
    assert.ok(row[4].bad && row[4].note === "episode 3: data or video is missing");
    assert.equal(row[5].state, "Stopped unexpectedly");
    assert.ok(!row[5].note.includes("not changed")); // an upload may have changed the repository
    assert.ok(row[6].note.includes("Your original data was not changed."));
    assert.ok(!row[7].bad && row[7].state === "Cancelled");
    view.jobs = [];
    assert.equal(view.jobGroups().length, 0);
    """
    )


def test_unknown_progress_has_no_number():
    _run_panel_script(
        SETUP
        + """
    for (const progress of [null, undefined, "0.5", NaN]) {
      view.jobs = [job("1", "running", { progress, phase: "uploading" })];
      const [row] = view.jobRows();
      assert.equal(row.fraction, null);
      assert.equal(row.note, "uploading");
    }
    view.jobs = [job("1", "running", { progress: 1, phase: "downloading" })];
    assert.equal(view.jobRows()[0].fraction, 0.99); // it still runs
    """
    )
    page = panel_page.html()
    assert ':aria-valuenow="j.fraction === null ? null' in page


def test_unknown_job_kind_is_still_shown():
    _run_panel_script(
        SETUP
        + """
    view.jobs = [job("1", "paused", { kind: "defrost", dataset: null, message: "why" })];
    const [group] = view.jobGroups();
    assert.equal(group.title, "Finished"); // nothing to wait for or to cancel, as far as is known
    const [{ kind, dataset, state }] = group.rows;
    assert.equal([kind, dataset, state].join(), "defrost,—,paused");
    """
    )


def test_a_started_job_leads_to_activity():
    _run_panel_script(
        SETUP
        + """
    view.datasets = [{ dataset_id: "d1", name: "pick_cube" }];
    view.selected = "id:d1";
    assert.equal(await view.submitJob("hub_push", view.datasetRows()[0], {}), "");
    assert.equal(location.hash, "#/activity");
    view.selected = null; // the user went on: the job is counted, the page stays
    location.hash = "#/control";
    const before = reads();
    await view.submitJob("hub_push", { id: "d1", name: "pick_cube" }, {});
    await settle();
    assert.equal(location.hash, "#/control");
    assert.equal(reads(), before + 1);
    """
    )


def test_count_polls_only_while_jobs_are_active():
    _run_panel_script(
        SETUP
        + """
    await view.loadJobs(); // once when the panel opens
    assert.equal(view.activeJobs(), 0);
    assert.equal(waits().length, 0);
    jobs = [job("1", "running"), job("2", "queued"), job("3", "done")];
    await view.loadJobs();
    assert.equal(view.activeJobs(), 2);
    assert.equal(waits().map((t) => t.ms).join(), "10000");
    await go("#/activity");
    assert.equal(waits().map((t) => t.ms).join(), "2000");
    jobs = [job("1", "done"), job("2", "done"), job("3", "done")];
    await view.loadJobs();
    assert.equal(waits().map((t) => t.ms).join(), "2000"); // the open page goes on looking
    await go("#/control");
    timers.length = 0;
    await view.loadJobs();
    assert.equal(waits().length, 0);
    // an agent that does not answer for a moment does not end the count
    jobs = [job("1", "running")];
    await view.loadJobs();
    timers.length = 0;
    down = true;
    await view.loadJobs();
    assert.ok(view.jobsError && view.activeJobs() === 1);
    assert.equal(waits().map((t) => t.ms).join(), "10000");
    """
    )


def test_hidden_tab_does_not_poll():
    _run_panel_script(
        SETUP
        + """
    jobs = [job("1", "running")];
    await view.loadJobs();
    const [next] = waits();
    document.hidden = true;
    const before = reads();
    next.fn(); // hidden while it waited
    await settle();
    assert.equal(reads(), before);
    assert.equal(waits().length, 0);
    view.tabShown(); // a change that leaves it hidden
    await settle();
    assert.equal(reads(), before);
    document.hidden = false;
    view.tabShown();
    await settle();
    assert.equal(reads(), before + 1);
    assert.equal(waits().map((t) => t.ms).join(), "10000");
    jobs = [];
    await view.loadJobs();
    const quiet = reads();
    view.tabShown(); // nothing active and another page: nothing to ask
    await settle();
    assert.equal(reads(), quiet);
    """
    )
    assert '@visibilitychange.document="tabShown()"' in panel_page.html()


def test_no_notice_for_jobs_that_ended_before_the_page_opened():
    _run_panel_script(
        SETUP
        + """
    down = true;
    await view.loadJobs(); // the first answer is lost: still nothing is known
    down = false;
    jobs = [job("1", "done"), job("2", "failed"), job("3", "running")];
    await view.loadJobs();
    assert.equal(view.toast, "");
    """
    )


def test_notice_once_per_job():
    _run_panel_script(
        SETUP
        + """
    const told = [];
    view.showToast = (text, { kind } = {}) => told.push([text, kind]);
    jobs = [job("1", "running"), job("2", "running", { dataset: "old_try" }), job("3", "running"),
      job("4", "running")];
    await view.loadJobs();
    jobs = [job("1", "done"), ...jobs.slice(1)];
    await view.loadJobs();
    await view.loadJobs();
    assert.equal(told.splice(0).join("|"), "Upload finished: pick_cube,success");
    jobs = [jobs[0], job("2", "failed", { dataset: "old_try" }), job("3", "cancelled"), jobs[3]];
    await view.loadJobs();
    assert.equal(told.splice(0).join("|"),
      "Upload failed: old_try · Upload cancelled: pick_cube,error");
    await go("#/activity"); // it shows there anyway
    jobs = [...jobs.slice(0, 3), job("4", "done")];
    await view.loadJobs();
    await go("#/control");
    await view.loadJobs();
    assert.equal(told.length, 0);
    """
    )


def test_activity_shows_that_a_training_runs_without_asking_hugging_face():
    _run_panel_script(
        SETUP
        + """
    const run = { id: "1", state: "running", steps: 10, open: true };
    const runs = [run, { ...run, id: "2", state: "done" }], other = fetch;
    fetch = async (url, options = {}) => {
      const answer = await other(url, options);
      return String(url) === "/api/training" ? respond({ runs, look: true }) : answer;
    };
    await go("#/activity");
    assert.equal(view.activeTrainings(), 1);
    assert.ok(calls.some(([url]) => url === "/api/training"));
    assert.ok(calls.every(([, method]) => method === "GET"));
    """
    )


def test_the_word_jobs_is_not_shown():
    """A user knows uploads and copies, not the queue behind them."""
    _run_panel_script("""
    const texts = [];
    const collect = (value) => {
      if (typeof value === "string") texts.push(value);
      else if (typeof value === "function") texts.push(String(value).replace(/^[^=]*=>/, ""));
      else if (value && typeof value === "object") Object.values(value).forEach(collect);
    };
    const { jobs: heading, ...rest } = T; // of the Control page: the state of the robot
    collect(rest);
    const found = texts.filter((t) => /\\\\b[Jj]obs\\\\b/.test(t));
    assert.equal(found.join(" | "), "");
    """)


@pytest.mark.parametrize("name", ["cancelJob(j.id)", "toggleJobLog(j.id)"])
def test_every_button_of_a_job_is_left_alone_by_the_recording(name):
    page = panel_page.html()
    block = page[page.index('class="pagebody activity-page"') :]
    assert name in block[: block.index("page === 'diagnostics'")]
    script = """
    const seen = [];
    Object.assign(view, { recordNext: () => seen.push("NEXT"), askRerecord: () => seen.push("REDO"),
      askStop: () => seen.push("END"), estop: () => seen.push("STOP"),
      recordingActive: () => true });
    const closest = (list) => (list.split(", ").includes(".activity-page") ? {} : null);
    const target = { tagName: "BUTTON", closest };
    for (const key of ["ArrowLeft", "ArrowRight", "Escape", "Enter"]) {
      view.onKey({ key, target, preventDefault() {} });
    }
    assert.equal(seen.join(), "");
    view.onKey({ key: " ", code: "Space", target, preventDefault() {} });
    assert.equal(seen.join(), "STOP");
    """
    _run_panel_script(script)


def test_the_menu_shows_the_count():
    link = re.search(r'<a class="navlink" href="#/activity".*?</a>', panel_page.html(), re.S)[0]
    assert "activeJobs()" in link
