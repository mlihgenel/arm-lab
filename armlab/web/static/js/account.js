"use strict";
// Settings, Hugging Face: the account of the agent's computer, signing in with a code and out.
// The token goes from Hugging Face to that computer; this page only shows the code.

const HUB_URL = "/api/hub";
const HUB_LOGIN_URL = "/api/hub/login";
const HUB_LOGIN_OPEN = ["starting", "waiting", "saving"];
const HUB_LOGIN_POLL_MS = 2000;

const accountMixin = {
    hubAccount: null,
    hubBusy: false,
    hubAgain: false, // asked for while an older question was still open
    hubError: "",
    hubLogin: null, // what the agent says about signing in and out
    hubLoginAsked: 0,
    hubLoginTimer: null,
    hubLoginBusy: "", // the address of the change that is being sent
    hubLoginError: "",
    hubSignedIn: "", // the user of a sign-in that ended while this page was open
    hubOpened: false, // its page was opened for the code that waits
    hubAsk: null, // null | "in" | "out": what waits for a yes

    async loadHubAccount(refresh = false) {
      if (this.hubBusy) {
        this.hubAgain = true;
        return;
      }
      this.hubBusy = true;
      this.hubError = "";
      try {
        const r = await panelFetch(HUB_URL + (refresh ? "?refresh=1" : ""));
        if (!r.ok) throw new Error();
        this.hubAccount = await r.json();
      } catch {
        this.hubAccount = null;
        this.hubError = T.hubStates.unreachable;
      } finally {
        this.hubBusy = false;
      }
      if (this.hubAgain) {
        this.hubAgain = false;
        await this.loadHubAccount();
      }
    },
    async loadHub(refresh = false) {
      await Promise.all([this.loadHubAccount(refresh), this.loadHubLogin()]);
    },
    hubShown() { return this.page === "settings" && this.settingsTab === "hub"; },
    hubOpen() { return HUB_LOGIN_OPEN.includes(this.hubLogin?.state); },
    async loadHubLogin() {
      const mine = ++this.hubLoginAsked;
      try {
        const r = await panelFetch(HUB_LOGIN_URL);
        if (r.ok) {
          const login = await r.json();
          if (mine === this.hubLoginAsked) await this.takeHubLogin(login);
        }
      } catch (e) { /* asked again below; the code stays readable */ }
      if (mine === this.hubLoginAsked) this.followHubLogin();
    },
    async takeHubLogin(login) {
      const before = this.hubOpen();
      this.hubLogin = login;
      if (login.state !== "done") this.hubSignedIn = "";
      else if (before) {
        this.hubSignedIn = login.user || "";
        await this.loadHubAccount();
      }
    },
    followHubLogin() {
      clearTimeout(this.hubLoginTimer);
      if (!this.hubOpen()) return;
      this.hubLoginTimer = setTimeout(() => {
        if (this.hubShown()) return this.loadHubLogin();
      }, HUB_LOGIN_POLL_MS);
    },
    // One change at a time, only from the tab in control. True when the agent did it.
    async postHub(url) {
      if (!this.operator || this.hubLoginBusy) return false;
      this.hubAsk = null;
      this.hubLoginBusy = url;
      this.hubLoginError = "";
      this.hubLoginAsked += 1; // an answer that is still on its way is older than this
      try {
        const r = await panelFetch(url, { method: "POST" });
        if (!r.ok) {
          this.hubLoginError = await refusalReason(r);
          return false;
        }
        return true;
      } catch (e) {
        this.hubLoginError = T.netError;
        return false;
      } finally {
        await this.loadHubLogin();
        this.hubLoginBusy = "";
      }
    },
    async askHubSignIn() {
      if (!this.hubCanSignIn()) return;
      this.hubSignedIn = "";
      if (this.hubAccount?.token_source === "saved") this.hubAsk = "in";
      else await this.startHubSignIn();
    },
    hubStarting() { return this.hubLoginBusy === HUB_LOGIN_URL || this.hubLogin?.state === "starting"; },
    async startHubSignIn() {
      this.hubSignedIn = "";
      this.hubOpened = false;
      if (!(await this.postHub(HUB_LOGIN_URL))) return;
      const { user_code: code, url } = this.hubLogin || {};
      if (!code || !url) return;
      // Hugging Face asks for the code. Copied before its page takes the focus; when that does not
      // work, the user must read the code here first and opens the page with the button.
      await this.copyRevision("hub-code", code);
      if (this.revisionCopy?.ok) this.openHubPage(url);
    },
    openHubPage(url) {
      const tab = open("", "_blank");
      if (!tab) return; // blocked by the browser
      tab.opener = null;
      tab.location = url;
      this.hubOpened = true;
    },
    hubStep() { return this.hubOpened ? T.hubLogin.opened : T.hubLogin.stepOpen; },
    async cancelHubSignIn() { await this.postHub(`${HUB_LOGIN_URL}/cancel`); },
    askHubSignOut() {
      if (!this.hubCanSignOut()) return;
      this.hubSignedIn = "";
      this.hubAsk = "out";
    },
    async confirmHubSignOut() {
      if (await this.postHub(`${HUB_URL}/logout`)) await this.loadHubAccount();
    },
    hubFree() { return Boolean(this.operator && this.hubLogin && !this.hubLoginBusy && !this.hubOpen()); },
    hubCanSignIn() { return this.hubFree() && !this.hubLogin.sign_in_problem; },
    hubCanSignOut() {
      return this.hubFree() && this.hubAccount?.token_source === "saved" && !this.hubLogin.sign_out_problem;
    },
    hubSignInLabel() {
      if (this.hubAccount?.state === "signed_in") return T.hubLogin.other;
      return this.hubAccount?.token_source === "saved" ? T.hubLogin.again : T.hubLogin.signIn;
    },
    // Why a button is off, or what to do instead.
    hubWhy() {
      if (!this.hubLogin) return "";
      if (!this.operator) return this.hubOpen() ? T.hubLogin.elsewhere : T.viewOnlyWhy;
      return this.hubLogin.sign_in_problem
        || (this.hubAccount?.token_source ? this.hubLogin.sign_out_problem : "") || "";
    },
    // How the last sign-in ended. An old success is not news.
    hubOutcome() {
      const state = this.hubLogin?.state;
      if (state === "done") return this.hubSignedIn ? T.hubLogin.done(this.hubSignedIn) : "";
      return T.hubLogin.ends[state] || (state === "failed" ? this.hubLogin.error : "") || "";
    },
    hubLeft() {
      const s = this.hubLogin?.expires_in;
      if (!Number.isFinite(s)) return "";
      return T.hubLogin.left(`${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`);
    },
};
