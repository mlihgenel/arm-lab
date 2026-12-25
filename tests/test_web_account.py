"""Settings → Hugging Face in the panel: signing in with a code, and signing out."""

from __future__ import annotations

from armlab.web import page as panel_page
from tests.test_web_static import _run_panel_script

_SERVER = """
const calls = [];
const hub = {
  account: { state: "signed_in", user: "me", orgs: [], computer: "lab-pc", token_source: "saved",
    checked_at: "2026-12-23T10:00:00" },
  login: { state: "idle", user_code: null, url: null, expires_in: null, user: null, error: null,
    sign_in_problem: null, sign_out_problem: null },
  refuse: null,
};
const waiting = { ...hub.login, state: "waiting", user_code: "ABCD-1234", expires_in: 272,
  url: "https://hf.co/oauth/device" };
globalThis.fetch = async (url, options = {}) => {
  const method = options.method || "GET";
  calls.push(method + " " + url);
  const say = (body, status = 200) => ({ ok: status === 200, status, json: async () => body });
  if (method === "POST" && hub.refuse) return say({ ok: false, error: hub.refuse }, 409);
  if (url === "/api/hub/login" && method === "POST") hub.login = { ...waiting };
  if (url === "/api/hub/login/cancel") hub.login = { ...waiting, state: "idle", user_code: null };
  if (url === "/api/hub/logout") {
    hub.account = { ...hub.account, state: "no_login", user: null, token_source: null };
    return say({ ok: true });
  }
  return say(url.startsWith("/api/hub/login") ? { ...hub.login } : { ...hub.account });
};
const posts = () => calls.filter((c) => c.startsWith("POST"));
const did = []; // what the browser was asked to do, in order
const tab = { opener: "panel", location: "", close() { did.push("close"); } };
let clipboard = true, popups = true;
globalThis.navigator = { clipboard: { writeText: async (text) => {
  if (!clipboard) throw new Error("not allowed");
  did.push("copy " + text);
} } };
globalThis.open = (url) => { did.push("open " + url); return popups ? tab : null; };
view.operator = true;
view.page = "settings";
view.settingsTab = "hub";
"""


def script(body: str) -> None:
    _run_panel_script(_SERVER + body)


def test_the_code_is_shown_and_followed_until_signed_in():
    script("""
    clipboard = false;
    hub.account = { ...hub.account, state: "no_login", user: null, token_source: null };
    await view.loadHub();
    assert.equal(view.hubSignInLabel(), T.hubLogin.signIn);
    await view.askHubSignIn();
    assert.equal(view.hubAsk, null, "nothing to replace: no question");
    assert.equal(view.hubLogin.user_code, "ABCD-1234");
    assert.equal(view.hubLeft(), T.hubLogin.left("4:32"));
    const poll = timers.at(-1);
    assert.equal(poll.ms, 2000);
    hub.login = { ...hub.login, state: "done", user_code: null, url: null, user: "me" };
    hub.account = { ...hub.account, state: "signed_in", user: "me", token_source: "saved" };
    const before = timers.length;
    await poll.fn();
    assert.equal(view.hubAccount.user, "me", "the account is read again");
    assert.equal(view.hubOutcome(), T.hubLogin.done("me"));
    assert.equal(timers.length, before, "nothing left to ask about");
    """)


def test_one_click_copies_the_code_and_opens_hugging_face():
    """Copied first: a page in the background may not use the clipboard."""
    script("""
    await view.loadHub();
    await view.startHubSignIn();
    assert.deepEqual(did, ["copy ABCD-1234", "open "]);
    assert.equal(tab.location, "https://hf.co/oauth/device");
    assert.equal(tab.opener, null, "the other page gets no hold on the panel");
    assert.equal(view.hubStep(), T.hubLogin.opened);
    """)


def test_without_the_clipboard_the_code_is_read_before_the_page_opens():
    script("""
    clipboard = false;
    await view.loadHub();
    await view.startHubSignIn();
    assert.deepEqual(did, [], "the code would be out of sight behind the new tab");
    assert.equal(view.hubStep(), T.hubLogin.stepOpen);
    """)


def test_a_blocked_tab_leaves_the_button():
    script("""
    popups = false;
    await view.loadHub();
    await view.startHubSignIn();
    assert.equal(view.hubLogin.state, "waiting");
    assert.equal(view.hubStep(), T.hubLogin.stepOpen);
    """)


def test_no_tab_opens_without_a_new_code():
    script("""
    await view.loadHub();
    hub.refuse = "Wait for running uploads to finish first.";
    await view.startHubSignIn();
    hub.refuse = null;
    hub.login = { ...waiting };
    await view.loadHubLogin();
    await view.loadHubLogin();
    assert.deepEqual(did, [], "neither after a refusal nor when the page is only read again");
    """)


def test_replacing_a_login_asks_first():
    script("""
    await view.loadHub();
    assert.equal(view.hubSignInLabel(), T.hubLogin.other);
    await view.askHubSignIn();
    assert.equal(view.hubAsk, "in");
    assert.deepEqual(posts(), []);
    assert(T.hubLogin.replace("me", "lab-pc").includes("me"));
    await view.startHubSignIn();
    assert.equal(view.hubAsk, null);
    assert.deepEqual(posts(), ["POST /api/hub/login"]);
    """)


def test_sign_out_asks_first_and_reads_the_account_again():
    script("""
    await view.loadHub();
    view.askHubSignOut();
    assert.equal(view.hubAsk, "out");
    assert.deepEqual(posts(), []);
    await view.confirmHubSignOut();
    assert.deepEqual(posts(), ["POST /api/hub/logout"]);
    assert.equal(view.hubAccount.state, "no_login");
    assert.equal(view.hubCanSignOut(), false);
    """)


def test_a_viewer_can_do_nothing_and_is_told_why():
    script("""
    view.operator = false;
    await view.loadHub();
    await view.askHubSignIn();
    view.askHubSignOut();
    await view.startHubSignIn();
    await view.confirmHubSignOut();
    await view.cancelHubSignIn();
    assert.deepEqual(posts(), []);
    assert.equal(view.hubAsk, null);
    assert.equal(view.hubWhy(), T.viewOnlyWhy);
    hub.login = { ...waiting, user_code: null, url: null };
    await view.loadHubLogin();
    assert.equal(view.hubWhy(), T.hubLogin.elsewhere, "a code waits in the tab in control");
    """)


def test_where_it_is_not_offered_the_reason_takes_its_place():
    script("""
    const command = "On lab-pc, run hf auth login, then press Refresh.";
    hub.login = { ...hub.login, sign_in_problem: command };
    await view.loadHub();
    assert.equal(view.hubCanSignIn(), false);
    assert.equal(view.hubWhy(), command);
    assert.equal(view.hubCanSignOut(), true, "signing out still works there");
    hub.login = { ...hub.login, sign_in_problem: null, sign_out_problem: "no name" };
    await view.loadHubLogin();
    assert.equal(view.hubCanSignOut(), false);
    assert.equal(view.hubWhy(), "no name");
    hub.account = { ...hub.account, state: "no_login", user: null, token_source: null };
    await view.loadHubAccount(true);
    assert.equal(view.hubWhy(), "", "signed out: why one cannot sign out says nothing");
    """)


def test_a_refusal_and_a_lost_connection_are_shown():
    script("""
    await view.loadHub();
    hub.refuse = "Wait for running uploads to finish first.";
    await view.startHubSignIn();
    assert.equal(view.hubLoginError, hub.refuse);
    assert.equal(view.hubLoginBusy, "");
    globalThis.fetch = async () => { throw new Error("offline"); };
    await view.startHubSignIn();
    assert.equal(view.hubLoginError, T.netError);
    """)


def test_the_ends_are_told_apart():
    script("""
    await view.loadHub();
    for (const state of ["denied", "expired"]) {
      hub.login = { ...hub.login, state };
      await view.loadHubLogin();
      assert.equal(view.hubOutcome(), T.hubLogin.ends[state]);
      assert.equal(view.hubCanSignIn(), true, "it can be tried again");
    }
    hub.login = { ...hub.login, state: "failed", error: "No answer." };
    await view.loadHubLogin();
    assert.equal(view.hubOutcome(), "No answer.");
    hub.login = { ...hub.login, state: "done", user: "me", error: null };
    view.hubLogin = null;
    await view.loadHubLogin();
    assert.equal(view.hubOutcome(), "", "an old success is not news");
    """)


def test_a_dropped_question_goes_on_and_leaving_the_page_ends_it():
    script("""
    await view.loadHub();
    hub.login = { ...waiting };
    await view.loadHubLogin();
    const answer = globalThis.fetch;
    globalThis.fetch = async () => { throw new Error("offline"); };
    let before = timers.length;
    await timers.at(-1).fn();
    assert.equal(timers.length, before + 1, "asked again after a lost answer");
    assert.equal(view.hubLogin.user_code, "ABCD-1234", "the code stays readable");
    globalThis.fetch = answer;
    view.settingsTab = "general";
    before = timers.length;
    calls.length = 0;
    await timers.at(-1).fn();
    assert.equal(timers.length, before);
    assert.deepEqual(calls, []);
    """)


def test_coming_back_from_hugging_face_asks_at_once():
    """The code is approved in another tab, where timers of this one hardly run."""
    script("""
    globalThis.document = { ...document, hidden: false };
    view.paired = true;
    await view.loadHub();
    calls.length = 0;
    view.$refs = {};
    view.tabShown();
    assert(calls.includes("GET /api/hub/login"));
    """)


def test_an_older_answer_does_not_bring_the_code_back():
    script("""
    await view.loadHub();
    const answer = globalThis.fetch;
    let release;
    globalThis.fetch = async () => {
      await new Promise((go) => { release = go; });
      return { ok: true, json: async () => ({ ...waiting }) };
    };
    const slow = view.loadHubLogin();
    globalThis.fetch = answer;
    hub.login = { ...hub.login, state: "waiting" };
    await view.cancelHubSignIn();
    release();
    await slow;
    assert.equal(view.hubLogin.state, "idle");
    """)


def test_the_question_takes_the_focus_and_escape_closes_it():
    script("""
    await view.loadHub();
    await view.askHubSignIn();
    assert.equal(view.confirmKey(), "hub-login");
    view.closeConfirms();
    assert.equal(view.hubAsk, null);
    assert.equal(view.confirmKey(), "");
    """)


def test_waiting_for_the_code_is_shown_at_once():
    script("""
    await view.loadHub();
    assert.equal(view.hubStarting(), false);
    const starting = view.startHubSignIn();
    assert.equal(view.hubStarting(), true, "before Hugging Face has answered");
    await starting;
    assert.equal(view.hubStarting(), false);
    const leaving = view.cancelHubSignIn();
    assert.equal(view.hubStarting(), false);
    await leaving;
    """)


def test_the_page_never_asks_for_a_token():
    html = panel_page.render()
    section = html.split("<!-- Hugging Face -->")[1].split("<!-- Training limit -->")[0]
    assert "<input" not in section and "<textarea" not in section
    assert 'target="_blank" rel="noopener noreferrer"' in section
    row = section.split('@click="askHubSignIn()"')[0].rsplit('<div class="btnrow"', 1)[1]
    assert "hubAsk" not in row, "the button stays, so Escape can give the focus back to it"
    assert "hubLogin.user_code" in section and ':href="hubLogin?.url || null"' in section
    assert '"/static/js/account.js"' in html
