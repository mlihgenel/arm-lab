"""The Datasets page: the list with its search and filter, and the page of one dataset."""

import re

import pytest

from tests import panel_page
from tests.test_web_static import _FAKE_DOM, _run_panel_script

SETUP = """
    const calls = [];
    let rows = [], answer = {};
    const respond = (body, status = 200) => ({ ok: status < 300, status, json: async () => body });
    fetch = async (url, options = {}) => {
      calls.push([String(url), options.method || "GET", options.body && JSON.parse(options.body)]);
      if (String(url) === "/api/datasets") return respond({ datasets: rows });
      if (String(url) === "/api/hub") return respond({ user: "me" });
      if (String(url) === "/api/jobs/preview") return respond({ plan: answer });
      return respond({});
    };
    globalThis.location = { hash: "" };
    globalThis.history = { replaceState: (a, b, url) => { location.hash = url; } };
    view.$refs = {};
    view.$nextTick = (fn) => fn();
    view.operator = view.paired = true;
    const settle = async () => { for (let i = 0; i < 60; i++) await null; };
    const go = async (hash) => { location.hash = hash; view.route(); await settle(); };
    const row = (id, more) => ({ dataset_id: id, name: id, root_kind: "write", episodes: 10,
      fps: 30,
      frames: 6000, cameras: ["front", "top"], task: "Pick up the cube", path: "/data/" + id,
      created_at: "2020-01-02T09:40:00", recording_status: "complete",
        revision_status: "unverified",
      timing_problems: 0, problems: [], ...more });
    const uploaded = { hub_revision: "a".repeat(40), revision_status: "uploaded",
      hub: "https://huggingface.co/datasets/me/cubes" };
    const only = (more) => { view.datasets = [row("d1", more)]; return view.datasetRows()[0]; };
"""


# ---------------------------------------------------------------- the list


def test_dataset_status_priority():
    _run_panel_script(
        SETUP
        + """
    const changed = { ...uploaded, revision_status: "local_changes" };
    const status = (more) => { const s = only(more).status; return [s.label, s.tone].join("/"); };
    const late = { timing_problems: 2 };
    assert.equal(status({ ...changed, ...late, recording_status: "in_progress" }),
      "Open session/busy");
    assert.equal(status({ ...changed, ...late, recording_status: "incomplete" }),
      "Not completed/warn");
    assert.equal(status({ ...changed, ...late, recording_status: "invalid" }), "Check failed/bad");
    assert.equal(status({ ...changed, ...late }), "2 episodes with timing problems/warn");
    assert.equal(status({ ...changed, timing_problems: 1 }), "1 episode with timing problems/warn");
    assert.equal(status(changed), "Local changes/soft");
    assert.equal(status(uploaded), "Uploaded/ok");
    assert.equal(status({}), "Not uploaded/");
    assert.equal(status({ recording_status: "repaired" }), "Not uploaded/");
    assert.equal(status({ ...changed, linked: true }), "Linked folder/warn");
    // uploaded once, but nobody can say now whether this copy is still the same
    assert.equal(status({ ...uploaded, revision_status: "unverified" }), "Verification needed/");
    """
    )
    html = panel_page.html().split('class="pagebody datasets-page"')[1].split('class="back"')[0]
    assert html.count('class="tag"') == 1, "one label per row"


def test_the_length_is_worked_out_and_unknown_numbers_stay_unknown():
    _run_panel_script(
        SETUP
        + """
    const length = (frames, fps) => only({ frames, fps }).duration;
    assert.equal(length(6000, 30), "3 min 20 s");
    assert.equal(length(1260, 30), "42 s");
    assert.equal(length(9000, 30), "5 min");
    assert.equal(length(30 * 7260, 30), "2 h 1 min");
    for (const [frames, fps] of [[null, 30], [6000, null], [6000, 0]]) {
      assert.equal(length(frames, fps), "—");
    }
    const none = only({ episodes: null, frames: null, fps: null, cameras: null, task: null,
      created_at: null });
    assert.deepEqual([none.episodes, none.frames, none.fps, none.cameras, none.date,
      none.day].join(), "—,—,—,—,—,—");
    assert.equal(only({}).frames, "6,000");
    assert.equal(only({}).day, "2 Jan 2020");
    assert.equal(only({ created_at: "nonsense" }).day, "—");
    const now = new Date(), pad = (n) => String(n).padStart(2, "0");
    const today = [now.getFullYear(), pad(now.getMonth() + 1), pad(now.getDate())].join("-");
    assert.equal(only({ created_at: today + "T00:00:01" }).day, "Today");
    """
    )


def test_search_matches_name_and_task():
    _run_panel_script(
        SETUP
        + """
    view.datasets = [row("pick_cube"), row("stack", { task: "Stack two BLOCKS" }), row("old",
      { task: null })];
    const found = (text) => { view.datasetQuery = text; return view.shownDatasets().map((d) =>
      d.id).join(); };
    assert.equal(found(""), "pick_cube,stack,old");
    assert.equal(found(" CUBE "), "pick_cube");
    assert.equal(found("blocks"), "stack");
    assert.equal(found("—"), "", "the sign for no task is not a task");
    assert.equal(found(".*"), "", "typed text is not a pattern");
    """
    )


def test_filters_count_every_dataset_once():
    _run_panel_script(
        SETUP
        + """
    view.datasets = [row("a", uploaded), row("b", { ...uploaded,
      revision_status: "local_changes" }), row("c"),
      row("d", { recording_status: "incomplete" }), row("e", { ...uploaded, timing_problems: 1 }),
      row("f", { recording_status: "in_progress" }), row("g", { linked: true,
        problems: ["Linked folder"] })];
    const shown = (key) => { view.datasetFilter = key; return view.shownDatasets().map((d) => d.id)
      .join(""); };
    assert.equal(["all", "ready", "local", "attention"].map(shown).join(" "), "abcdefg ab c deg");
    assert.equal(view.datasetFilters().map((f) => f.label + " " + f.count).join(", "),
      "All 7, Ready to train 2, Not uploaded 1, Needs attention 3");
    view.datasetFilter = "all";
    assert.equal(view.datasetTotals(), "7 datasets, 70 episodes");
    view.datasetFilter = "ready";
    assert.equal(view.datasetTotals(), "2 of 7 datasets, 20 episodes");
    """
    )


def test_filter_with_no_match_can_be_cleared():
    _run_panel_script(
        SETUP
        + """
    view.datasets = [row("a")];
    view.datasetQuery = "nothing like it"; view.datasetFilter = "ready";
    assert.equal(view.shownDatasets().length, 0);
    view.clearDatasetFilter();
    assert.equal(view.shownDatasets().length, 1);
    assert.equal(view.datasetQuery + view.datasetFilter, "all");
    """
    )
    html = panel_page.html()
    assert 'x-show="datasets.length && !shownDatasets().length"' in html
    assert '@click="clearDatasetFilter()"' in html


def test_the_search_stays_while_a_dataset_is_open():
    _run_panel_script(
        SETUP
        + """
    rows = [row("a"), row("b")];
    await go("#/datasets");
    view.datasetQuery = "a";
    await go("#/datasets/id:a");
    await go("#/datasets");
    assert.equal(view.datasetQuery, "a");
    """
    )


def test_names_with_html_are_shown_as_text():
    html = panel_page.html()
    assert "x-html" not in html and "innerHTML" not in html
    _run_panel_script(
        SETUP
        + """
    const name = '<img src=x onerror="alert(1)">';
    const d = only({ name, task: name });
    assert.equal(d.name, name);
    assert.equal(d.task, name);
    """
    )


def test_datasets_with_one_name_show_their_folder():
    _run_panel_script(
        SETUP
        + """
    view.datasets = [row("a", { name: "same" }), row("b", { name: "same" }), row("c")];
    assert.equal(view.datasetRows().map((d) => d.twin).join(), "true,true,false");
    """
    )


def test_a_failed_reload_keeps_the_last_list():
    _run_panel_script(
        SETUP
        + """
    rows = [row("a")];
    await go("#/datasets/id:a");
    fetch = async () => { throw new Error("offline"); };
    await view.loadDatasets();
    assert.equal(view.datasetsError, true);
    assert.equal(view.selectedDataset().id, "a", "an unreadable list says nothing about this one");
    assert.equal(view.toast, "");
    """
    )
    html = panel_page.html().split('class="pagebody datasets-page"')[1]
    assert "T.trainListOld" in html.split('class="back"')[0]


def test_a_table_heading_starts_with_a_capital():
    _run_panel_script(
        """
    for (const [key, text] of Object.entries(T)) {
      if (/^(col|model)[A-Z]/.test(key) && typeof text === "string") assert.match(text, /^[A-Z]/,
        key);
    }
    """
    )


# ---------------------------------------------------------------- one dataset


def test_dataset_main_action_follows_its_state():
    _run_panel_script(
        SETUP
        + """
    const action = (more) => {
      const a = view.datasetAction(only(more));
      assert.ok(Object.values(a).every((v) => typeof v === "string"),
        "Alpine would call a function");
      return [a.command, a.why].join("|");
    };
    assert.equal(action({}), "upload|");
    assert.equal(action(uploaded), "train|");
    assert.equal(action({ ...uploaded, revision_status: "local_changes" }), "train|");
    assert.equal(action({ ...uploaded, timing_problems: 3 }), "train|",
      "late frames do not stop a training");
    assert.equal(action({ ...uploaded, root_kind: "read" }), "train|");
    assert.equal(action({ recording_status: null }), "upload|", "older datasets can be sent");
    assert.ok(action({ recording_status: "incomplete" }).includes("armlab dataset repair d1"));
    assert.ok(action({ recording_status: "invalid", problems: ["bad"] })
      .includes("armlab dataset validate d1"));
    assert.ok(action({ recording_status: "in_progress" }).includes("session"));
    assert.ok(action({ linked: true, problems: ["Linked folder: select"] })
      .includes("Linked folder"));
    view.operator = false;
    assert.equal(action(uploaded), "train|" + T.viewOnlyWhy);
    """
    )


def test_the_main_action_opens_the_form_or_the_training():
    _run_panel_script(
        SETUP
        + """
    rows = [row("a"), row("b", uploaded), row("c", { recording_status: "incomplete" })];
    await go("#/datasets/id:a");
    view.runDatasetAction(view.selectedDataset());
    await settle();
    assert.equal(view.datasetTab, "upload");
    assert.equal(view.upload.repo_id, "me/a");
    assert.equal(location.hash, "#/datasets/id:a");
    await go("#/datasets/id:b");
    view.runDatasetAction(view.selectedDataset());
    assert.equal(location.hash, "#/training/new/dataset/b");
    await go("#/datasets/id:c");
    view.runDatasetAction(view.selectedDataset());
    assert.equal(view.datasetTab + location.hash, "overview#/datasets/id:c",
      "what is off does nothing");
    """
    )


def test_an_added_dataset_says_where_it_is_from():
    _run_panel_script(
        SETUP
        + """
    const from = (imported) => view.datasetDetails(only({ imported })).find((f) =>
      f.label === T.addedFrom)?.value;
    assert.equal(from(null), undefined);
    assert.equal(from({ source: "hub", repo_id: "lab/cubes", revision: "b".repeat(40),
      at: "2026-12-20T10:00:00" }),
      "Hugging Face: lab/cubes (bbbbbbb), 2026-12-20 10:00");
    assert.equal(from({ source: "folder", at: "2026-12-20T10:00:00" }),
      "a folder on this computer, 2026-12-20 10:00");
    assert.equal(from({ source: "folder", at: 5 }), "a folder on this computer");
    const d = only({ imported: { source: "folder" } });
    assert.equal([d.canContinue, d.canEdit].join(), "false,true");
    for (const { label } of view.datasetDetails(d)) assert.match(label, /^[A-Z]/);
    """
    )


def test_checks_claim_only_what_is_known():
    _run_panel_script(
        SETUP
        + """
    const checks = (more) => view.datasetChecks(only(more)).map((c) => c.mark + c.text);
    assert.deepEqual(checks({ calibration_ok: true }).join("; "),
      "✓Recording completed; ✓No timing problems; ✓Recorded with the calibration in use now");
    assert.ok(checks({ calibration_ok: false }).includes("!Recorded with another calibration"));
    assert.ok(checks({}).includes("–Calibration not compared"));
    const added = checks({ imported: { source: "folder" }, calibration_ok: true });
    assert.equal(added.join("; "), "✓Checked when it was added", "nobody saw how it was recorded");
    const old = checks({ recording_status: null });
    assert.equal(old.join("; "), "–Not checked by arm-lab", "nothing was measured for it");
    assert.ok(checks({ timing_problems: 1 }).includes("!1 episode with timing problems"));
    assert.ok(checks({ recording_status: "repaired" })[0].startsWith("✓Repaired"));
    assert.ok(checks({ recording_status: "in_progress" })[0].startsWith("–Open session"));
    const bad = view.datasetChecks(only({ recording_status: "invalid",
      problems: ["episode 3: no video"] }))[0];
    assert.equal(bad.mark + bad.text, "✗Check failed");
    assert.ok(bad.note.includes("episode 3: no video"));
    """
    )


def test_changing_tab_drops_an_open_review():
    _run_panel_script(
        SETUP
        + """
    rows = [row("a"), row("b")];
    answer = { files: [], remove: [], replace: [], bytes: 1, approval: "x" };
    await go("#/datasets/id:a");
    const review = async () => {
      view.openDatasetTab("upload"); await settle();
      await view.startUpload();
      assert.equal(view.confirmKey(), "transfer");
    };
    await review();
    view.openDatasetTab("edit");
    assert.equal(view.confirmKey(), "");
    view.deleteConfirm = "a"; view.episodesToDelete = "2";
    view.openDatasetTab("overview");
    assert.equal(view.confirmKey() + view.episodesToDelete, "");
    await review();
    await go("#/datasets/id:b");
    assert.equal(view.transferReview, null);
    assert.equal(view.datasetTab, "overview");
    assert.equal(calls.filter(([url, m]) => url === "/api/jobs" && m === "POST").length, 0);
    """
    )


def test_a_late_preview_does_not_open_on_another_tab():
    _run_panel_script(
        SETUP
        + """
    rows = [row("a")];
    await go("#/datasets/id:a");
    view.openDatasetTab("upload"); await settle();
    const real = fetch;
    let give;
    fetch = (url, options) => (String(url).endsWith("/preview") ? new Promise((r) => { give = r;
      }) : real(url, options));
    const plan = respond({ plan: { files: [], remove: [], replace: [], bytes: 1, approval: "x" } });
    for (const leave of [() => view.openDatasetTab("edit"), () => { view.openDatasetTab("edit");
      view.openDatasetTab("upload"); }]) {
      view.openDatasetTab("upload"); await settle();
      const asked = view.startUpload();
      leave();
      give(plan);
      await asked;
      assert.equal(view.transferReview, null);
      assert.equal(view.transferChecking, false);
    }
    """
    )


def test_the_typed_repository_stays_when_the_tab_is_opened_again():
    _run_panel_script(
        SETUP
        + """
    rows = [row("a")];
    await go("#/datasets/id:a");
    view.openDatasetTab("upload"); await settle();
    view.upload.repo_id = "org/mine";
    view.openDatasetTab("overview"); view.openDatasetTab("upload"); await settle();
    assert.equal(view.upload.repo_id, "org/mine");
    """
    )


def test_duplicate_names_open_the_right_folder():
    _run_panel_script(
        SETUP
        + """
    rows = [row("a", { name: "same" }), row("b", { name: "same" })];
    await go("#/datasets/id:b");
    assert.equal(view.selectedDataset().path, "/data/b");
    view.openDatasetTab("upload"); await settle();
    await view.startUpload();
    view.openDatasetTab("edit");
    view.episodesToDelete = "1";
    await view.deleteEpisodes(view.selectedDataset());
    assert.equal(calls.filter(([, , body]) => body?.dataset_id).map(([, , body]) =>
      body.dataset_id).join(), "b,b");
    """
    )
    assert ':href="`#/datasets/id:${d.id}`"' in panel_page.html()


def test_missing_dataset_returns_to_the_list():
    _run_panel_script(
        SETUP
        + """
    rows = [row("a"), row("b")];
    await go("#/datasets/id:gone");
    assert.equal(location.hash, "#/datasets");
    assert.equal(view.toast, "This dataset is no longer here.");
    view.clearToast();
    await go("#/datasets/no_such_name");
    assert.equal(location.hash, "#/datasets");
    assert.equal(view.toast, "This dataset is no longer here.");
    """
    )


def test_an_edited_dataset_is_not_reported_as_missing():
    """Deleting episodes writes a new folder of the same name, and so gives it a new id."""
    _run_panel_script(
        SETUP
        + """
    rows = [row("a"), row("b")];
    await go("#/datasets/id:a");
    rows = [row("new", { name: "a", path: "/data/a" }), row("b")];
    await view.loadDatasets();
    assert.equal(location.hash, "#/datasets");
    assert.equal(view.toast, "This dataset was changed. Open it again.");
    view.clearToast();
    const job = (kind, state) => {
      view.jobs = [{ id: "j", kind, state, dataset: "my set", dataset_id: "a" }];
      return view.jobRows()[0].href;
    };
    assert.equal(job("delete_episodes", "done"), "#/datasets/my%20set");
    assert.equal(job("delete_episodes", "failed"), "#/datasets/id:a", "nothing changed");
    assert.equal(job("hub_push", "done"), "#/datasets/id:a");
    await go("#/datasets/a");
    assert.equal(location.hash, "#/datasets/id:new");
    assert.equal(view.toast, "");
    """
    )


def test_a_clear_button_that_goes_away_leaves_the_focus_in_its_field():
    _run_panel_script(
        SETUP
        + """
    const got = [];
    document.querySelector = (q) => ({ focus: () => got.push(q) });
    view.clearDatasetFilter();
    view.episodesToDelete = "2";
    view.clearEpisodes();
    assert.equal(view.episodesToDelete, "");
    assert.equal(got.join(), "#dataset-search,#episodes-delete");
    """
    )
    html = panel_page.html()
    assert 'id="dataset-search"' in html and '@click="clearEpisodes()"' in html


def test_a_dataset_the_user_removed_is_not_reported_as_missing():
    _run_panel_script(
        SETUP
        + """
    rows = [row("a")];
    await go("#/datasets/id:a");
    rows = [];
    await view.deleteDataset(view.selectedDataset());
    assert.equal(location.hash, "#/datasets");
    assert.equal(view.toast, "");
    assert.equal(view.datasetBack, "a", "so that the focus goes to the title of the list");
    // the focus must not go to a row that leaves with the next answer
    view.datasets = [row("a")];
    await go("#/datasets/id:a");
    view.loadDatasets = async () => {};
    await view.deleteDataset(view.selectedDataset());
    assert.equal(view.datasets.length, 0);
    """
    )


def test_the_list_is_read_again_when_a_job_ended():
    """The page of a dataset would say "Not uploaded" right after "Upload finished"."""
    _run_panel_script(
        SETUP
        + """
    rows = [row("a")];
    await go("#/datasets/id:a");
    view.jobs = []; view.tellFinishedJobs();
    calls.length = 0;
    view.jobs = [{ id: "j", kind: "hub_push", state: "done", dataset: "a" }];
    view.tellFinishedJobs();
    assert.equal(calls.map(([url]) => url).join(), "/api/datasets");
    """
    )


# ---------------------------------------------------------------- upload, copy, edit


def test_a_review_says_what_happens_to_each_file():
    _run_panel_script(
        """
    const plan = { files: ["a", "b", "c"], replace: ["a", "b"], changed_same_size: ["b"],
      remove: [], bytes: 184e6 };
    assert.equal(transferFiles(plan).map((f) => f.name + ":" + f.note).join(),
      "a:replaced,b:replaced,c:new");
    assert.equal(T.transferSize(3, 184e6), "3 files, 184 MB");
    assert.equal(T.transferSize(1, 512), "1 file, 512 bytes");
    assert.equal(T.transferSize(2, 1.5e9), "2 files, 1.5 GB");
    assert.equal(T.transferNew(1, 2), "1 new, 2 replaced");
    """
    )
    html = panel_page.html()
    review = html.split('data-confirm="transfer"')[1].split("</template>\n")[0]
    assert "transferReview.plan.remove" in html and "T.nothingRemoved" in html
    assert "transferReview.plan.warnings" in html
    assert "approveTransfer()" in review or "approveTransfer()" in html


def test_an_added_dataset_warns_before_it_is_made_public():
    html = panel_page.html()
    assert re.search(
        r'x-show="!upload\.private && d\.imported"[^>]*x-text="T\.uploadNotYours"', html
    )


def test_episode_boxes_and_text_are_one_choice():
    _run_panel_script(
        SETUP
        + """
    const d = only({ episodes: 10 });
    const choice = (text) => { view.episodesToDelete = text; return view.episodeChoice(d); };
    assert.equal(episodesText([1, 4, 5, 6]), "2, 5-7");
    assert.equal(episodesText([0, 1]), "1, 2");
    assert.equal(episodesText([]), "");
    let c = choice("2, 5-7");
    assert.equal(c.boxes.filter((b) => b.on).map((b) => b.n).join(), "2,5,6,7");
    assert.equal(c.boxes.length, 10);
    assert.equal(c.text, "4 chosen, 6 stay");
    assert.equal(c.count + c.why, "4");
    view.toggleEpisode(d, 6);
    assert.equal(view.episodesToDelete, "2, 5, 7");
    view.toggleEpisode(d, 1);
    assert.equal(view.episodesToDelete, "1, 2, 5, 7");
    c = choice("");
    assert.equal(c.count, 0);
    assert.equal(choice("2, 5-").why, T.episodesBad);
    assert.equal(choice("2, 5-").count, 0);
    assert.ok(choice("9-12").why.includes("1 to 10"));
    assert.equal(choice("1-10").why, T.episodesAll);
    const unknown = only({ episodes: null });
    view.episodesToDelete = "3";
    assert.equal(view.episodeChoice(unknown).boxes.length, 0);
    assert.equal(view.episodeChoice(unknown).why, "", "the agent checks it");
    """
    )


def test_why_a_dataset_cannot_be_edited_or_removed():
    _run_panel_script(
        SETUP
        + """
    const why = (more) => { const d = only(more); return [view.editWhy(d), view.removeWhy(d)]; };
    assert.deepEqual(why({}).join("|"), "|");
    for (const more of [{ root_kind: "read" }, { linked: true }, { name: "user/old" }]) {
      const [edit, remove] = why(more);
      assert.ok(edit && remove, JSON.stringify(more));
    }
    assert.ok(why({ recording_status: "in_progress" }).every((t) => t.includes("session")));
    const [edit, remove] = why({ recording_status: "incomplete" });
    assert.ok(edit.includes("repair") && remove === "", "a broken one can still go to the trash");
    assert.ok(why({ recording_status: null })[0]);
    view.operator = false;
    assert.deepEqual(why({}).join("|"), [T.viewOnlyWhy, T.viewOnlyWhy].join("|"));
    """
    )


# ---------------------------------------------------------------- keyboard


@pytest.mark.parametrize("key", ["Enter", "ArrowRight", "ArrowLeft", "Escape"])
def test_keys_on_the_page_are_not_for_the_recording(key):
    _run_panel_script(
        f"""
    const done = [], target = {{ tagName: "H2", closest: (list) => (list.split(", ")
      .includes(".datasets-page") ? {{}} : null) }};
    for (const name of ["recordNext", "askRerecord", "askStop", "closeDataset"]) view[name] = () =>
      done.push(name);
    view.recordingActive = () => true;
    view.selected = "id:a";
    view.onKey({{ key: "{key}", code: "{key}", target, preventDefault() {{}} }});
    assert.equal(done.join(), "");
    view.estop = () => done.push("estop");
    view.onKey({{ key: " ", code: "Space", target, preventDefault() {{}} }});
    assert.equal(done.join(), "estop");
    """
    )
    assert 'class="pagebody datasets-page"' in panel_page.html()


def test_the_focus_returns_to_the_row_that_was_opened():
    _run_panel_script(
        SETUP
        + _FAKE_DOM
        + """
    rows = [row("a"), row("b")];
    const links = { a: el("link-a"), b: el("link-b") };
    const find = document.querySelector;
    document.querySelector = (q) =>
      links[/id:(.)"/.exec(q)?.[1]] || (q.startsWith("a[") ? null : find(q));
    await go("#/datasets");
    view.focusRow();
    assert.equal(focused.join(), "", "nothing was opened yet");
    await go("#/datasets/id:a");
    await go("#/datasets/id:b");
    await go("#/datasets");
    view.focusRow();
    assert.equal(focused.join(), "link-b", "the last one that was open");
    // the box that closed with the dataset had sent the focus to the title of the page
    await go("#/datasets/id:a");
    document.activeElement = view.heading;
    await go("#/datasets");
    view.focusRow();
    assert.equal(document.activeElement.name, "link-a");
    // the user went somewhere else meanwhile
    await go("#/datasets/id:a");
    await go("#/datasets");
    document.activeElement = el("search");
    view.focusRow();
    assert.equal(document.activeElement.name, "search");
    // it is gone, or the filter hides it
    await go("#/datasets/id:b");
    await go("#/datasets");
    delete links.b;
    document.activeElement = document.body;
    view.focusRow();
    assert.equal(document.activeElement.name, "page-heading");
    """
    )


def test_a_viewer_sees_the_actions_closed_with_the_reason():
    html = panel_page.html().split('class="back" href="#/datasets"')[1].split("<!-- end -->")[0]
    for form in ("startUpload()", "sendToTarget(d)", "deleteEpisodes(d)"):
        after = html.split(f'@submit.prevent="{form}"')[1][:250]
        assert "<fieldset :disabled=" in after and "operator" in after, form
    assert ':disabled="Boolean(datasetAction(d).why)"' in html
    assert ':disabled="Boolean(removeWhy(d))"' in html


def test_check_on_hub_shows_problem_detail_in_error_style():
    html = panel_page.html()
    assert "d.hubCheckBad ? 'bad' : ''" in html
    _run_panel_script(
        """
    view.datasets = [
      {
        name: "a", dataset_id: "id-a", root_kind: "write", episodes: 1, frames: 30, fps: 30,
        hub: "https://huggingface.co/datasets/u/a", revision_status: "uploaded",
        hub_state: {
          state: "hub_differs",
          checked_at: "2026-12-22T22:08:24",
          detail: "Repository unavailable",
        },
      },
      {
        name: "b", dataset_id: "id-b", root_kind: "write", episodes: 1, frames: 30, fps: 30,
        hub: "https://huggingface.co/datasets/u/b", revision_status: "uploaded",
        hub_state: {
          state: "hub_verified",
          checked_at: "2026-12-22T21:53:59",
          detail: "Revision and visibility match",
        },
      },
    ];
    const [a, b] = view.datasetRows();
    assert.equal(a.hubCheckBad, true);
    assert.ok(a.hubCheck.includes("Hub differs"));
    assert.ok(a.hubCheck.includes("Repository unavailable"));
    assert.equal(b.hubCheckBad, false);
    assert.ok(b.hubCheck.includes("Verified on Hub"));
    assert.ok(!b.hubCheck.includes("Revision and visibility match"));
    """
    )


TIMING = """
    const late = (index, more) => ({ index, frames: 434, dup_frames: 23, missing: 0, ...more });
    const marked = (...list) => ({ timing_problems: list.length, timing_episodes: list });
"""


def test_checks_name_the_episode_with_a_timing_problem():
    _run_panel_script(
        SETUP
        + TIMING
        + """
    const check = (more) => view.datasetChecks(only(more)).find((c) => c.mark === "!");
    const one = check(marked(late(9)));
    assert.equal(one.text, "Episode 10: 23 of 434 camera frames repeated");
    assert.ok(one.note.length > 0);
    assert.equal(check(marked(late(1, { frames: 280, dup_frames: 2, missing: 20 }))).text,
      "Episode 2: 20 of 300 frames missing");
    assert.equal(check(marked(late(2, { frames: null, dup_frames: null, missing: null }))).text,
      "Episode 3: timing problem");
    assert.equal(check(marked(late(1), late(4), late(5), late(6))).text,
      "4 episodes with timing problems: 2, 5-7");
    // an agent or a file that does not tell which ones
    assert.equal(check({ timing_problems: 1 }).text, "1 episode with timing problems");
    assert.equal(check({ timing_problems: 2, timing_episodes: [late(1)] }).text,
      "2 episodes with timing problems");
    """
    )


def test_the_edit_view_marks_episodes_with_timing_problems():
    _run_panel_script(
        SETUP
        + TIMING
        + """
    const d = only(marked(late(1), late(9, { frames: 280, dup_frames: 2, missing: 20 })));
    const boxes = view.episodeChoice(d).boxes;
    assert.equal(boxes.filter((b) => b.why).map((b) => b.n).join(), "2,10");
    assert.equal(boxes[1].name, "Episode 2: 23 of 434 camera frames repeated");
    assert.equal(boxes[0].name, "Episode 1");
    assert.equal(boxes[1].on, false, "a mark chooses nothing");
    assert.equal(view.episodesToDelete, "");
    assert.equal(d.timingEpisodes.map((e) => e.text).join("; "),
      "Episode 2: 23 of 434 camera frames repeated; Episode 10: 20 of 300 frames missing");
    assert.equal(only({}).timingEpisodes.length, 0);
    """
    )
    edit = panel_page.html().split('class="episode-boxes"')[1].split("</form>")[0]
    assert "b.why" in edit and 'class="episode-marks"' in edit


def test_motion_warnings_are_visible_but_do_not_block_actions():
    _run_panel_script(
        SETUP
        + """
    const d = only({ warnings: [
      "Episode 2: the gripper never moved", "Episode 4 is a copy of episode 1"] });
    assert.equal(d.status.tone, "warn");
    assert.equal(d.status.label, "2 motion warnings");
    assert.equal(d.group, "attention");
    assert.ok(d.canSend && d.canContinue && d.canEdit);
    assert.equal(view.datasetAction(d).why, "");
    assert.equal(view.datasetChecks(d).filter(c => c.mark === "!").map(c => c.text).join("; "),
      "Episode 2: the gripper never moved; Episode 4 is a copy of episode 1");
    const uploadedWarn = only({ ...uploaded, warnings: ["Episode 2: the gripper never moved"] });
    assert.equal(view.datasetAction(uploadedWarn).command, "train");
    assert.equal(view.datasetAction(uploadedWarn).why, "");
    """
    )
