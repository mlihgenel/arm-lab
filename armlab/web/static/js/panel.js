"use strict";
// The one Alpine component; the page's other scripts add their methods to it.

// Fields where Space is a typed character (not checkboxes, radios, buttons or selects).
function isTextEntry(el) {
  if (!el) return false;
  if (el.isContentEditable) return true;
  const tag = (el.tagName || "").toLowerCase();
  if (tag === "textarea") return true;
  if (tag !== "input") return false;
  return !["checkbox", "radio", "button", "submit", "reset", "range", "color", "file", "image"].includes((el.type || "").toLowerCase());
}

// Whether an element is drawn (also a position:fixed one, whose offsetParent is null).
function isShown(el) {
  if (!el) return false;
  if (typeof el.getClientRects === "function") return el.getClientRects().length > 0;
  return el.offsetParent !== null;
}

function panel() {
  return Object.assign({
    status: {
      state: "DISCONNECTED", joints: {}, temp_c: {}, voltage_v: {}, calibration: {}, versions: {},
      job: {}, rest: {}, torque: null, camera: {},
    },
    connected: false,
    paired: false,
    pairingPending: true,
    operator: false,
    controlAskUntil: null, // until when free control is taken by itself; 0: not any more
    statusReady: false,
    pendingCommand: null,
    log: [],
    estopState: "", // "" | sending | confirmed | failed
    estopTimer: null,
    toast: "",
    toastCount: 0,
    toastKind: "error",
    toastSticky: false,
    toastSource: "",
    criticalToasts: {},
    announcementId: 0,
    criticalAnnouncements: [],
    politeAnnouncements: [],
    connectionEvent: "",
    criticalStateEvent: "",
    workerStaleEvent: false,
    discardEvent: "",
    lastErrors: {},
    confirming: false,
    restSaveConfirming: false,
    calibConfirmArm: null, // "both" | "follower" | "leader" while the confirm box is open
    rerecordConfirming: false,
    stopConfirming: false,
    audioOn: audioEnabled,
    form: loadForm(),
    recordErrors: {},
    datasets: [],
    datasetsLoaded: false,
    datasetsError: false,
    datasetsRequest: 0,
    camLive: false, // a stream URL is attached to the <img>
    camError: false, // the last attach failed; a retry is pending
    retry: 0,
    statusTimer: null,
    toastTimer: null,
    cfg: null,
    launcherPort: null,
    configRequest: 0,
    configPending: null,
    configRetryKey: null,
    configRetryAt: 0,
    T,
    PREVIEW_CHOICES,
    PREVIEW_WIDTHS,
    SETUP_STEPS,
    CAMERA_PAGES,
    RUN_LOOKS,
    theme: typeof storedTheme === "function" ? storedTheme() : "auto",
    THEMES: typeof THEMES === "undefined" ? [] : THEMES,
    page: "control",
    selected: null, // the dataset that is open: "id:<id>", or a name from an old bookmark
    datasetTab: "overview", // overview, upload or edit
    datasetQuery: "",
    datasetFilter: "all",
    datasetsAt: "", // when the list was read
    datasetBack: null, // the dataset that was open before the list
    viewMoved: false, // the view was reached from another one of its page: its title takes the focus
    deleteConfirm: null, // dataset ID waiting for "move to trash"
    focusBack: {}, // where the keyboard focus returns when a confirm box or the setup closes
    focusIn: {}, // the box the focus was moved into, per key
    focusToken: {}, // counts the open/close events of a key, so late frames can tell they are stale
    datasetErrors: {},
    episodesToDelete: "",
    jobs: [],
    jobsError: false,
    jobsTimer: null,
    jobsLoop: 0, // generation of the polling loop; older loops stop
    jobLogErrors: {},
    jobActionErrors: {},
    jobLogRequest: 0,
    jobLog: null, // {id, text} of the opened log
    upload: null, // the Hugging Face form of the open dataset
    targets: [], // computers to send datasets to (targets.yaml)
    sendTarget: "",
    transferReview: null,
    transferChecking: false,
    transferAsk: 0, // the newest preview asked for; an older answer opens nothing
    jobsTold: null, // finished jobs that need no notice; null until the first answer
    trainView: "runs", // view of the Training page, see trainingView()
    runId: null, // training that is open
    modelId: null, // training whose model is open, or that a new training goes on from
    trainFrom: null, // {kind, id} that a new training starts from
    trainFormError: "",
    trainFormAsked: "", // the owner of the form that was asked for last
    modelLoads: 0,
    modelInfo: null, // {id, ...what Hugging Face holds of it now} or {id, error}
    trainForm: null, // the form of a new training
    trainReview: null, // {id, request, plan} waiting for "Approve and start"
    trainBusy: false,
    training: [],
    trainingLoaded: false, // the list was read once
    trainingError: false,
    trainTimer: null,
    trainLoop: 0, // generation of the polling loop; older loops stop
    trainLog: null, // {id, text} of the opened log
    trainErrors: {},
    trainUnknown: 0, // trainings at Hugging Face that this version cannot read
    trainCharts: {}, // what /metrics answered, by training
    trainChartErrors: {},
    trainChartLoop: 0, // the newest round of questions; older ones stop
    trainCancelAsk: null, // training waiting for "stop it"
    routed: false,

    setTheme(theme) {
      this.theme = theme;
      applyTheme(theme);
    },

    async init() {
      this.$watch(() => this.tabTitle(), (title, was) => { if (title !== was) document.title = title; });
      this.$watch(() => this.estopState, (state, was) => {
        if (state !== was && (state === "sending" || state === "confirmed")) {
          this.announce(`${T.estop}: ${this.estopText()}`, true);
        }
      });
      // Alpine fires $watch(getter, cb) whenever any read dependency mutates (e.g. 10 Hz status),
      // even if the getter returns the same value; ignore unchanged values so focus stays put.
      this.$watch(() => this.setupMode(), (now, was) => {
        if (now === was) return;
        this.focusFor("setup", now, () => document.querySelector(".setup-dialog"), was);
      });
      this.$watch(() => this.confirmKey(), (now, was) => {
        if (now === was) return;
        this.focusFor("confirm", Boolean(now), () => this.visibleConfirm(now), Boolean(was));
      });
      document.title = this.tabTitle();
      const paired = await this.startPanelSession();
      this.pairingPending = false;
      if (paired) {
        this.route();
        this.open();
        this.loadDatasets();
        this.loadConfig();
        if (this.page !== "activity") this.loadJobs(); // for the count in the menu
      }
      if (!rafStarted) {
        rafStarted = true;
        requestAnimationFrame(renderFrame);
        // Browsers only allow audio after a user gesture: create/resume the context on the first one.
        window.addEventListener("pointerdown", ensureAudio, { capture: true });
        window.addEventListener("keydown", ensureAudio, { capture: true });
      }
    },

    // --- keyboard focus around confirm boxes and the setup -------------------------------------
    // Opening one moves the focus into it (a screen reader reads its question, Tab reaches its
    // buttons); closing it, by a button, Esc or a status change, gives the focus back to what
    // opened it. Without that a keyboard user lands on <body> and has to Tab from the top.
    visibleConfirm(key = "") {
      return Array.from(document.querySelectorAll(".confirm")).find(el =>
        isShown(el) && (!key || el.getAttribute("data-confirm") === key)) || null;
    },

    // ``wasOpen``: the box was already open and another took its place (the opener stays the
    // first one). Each call supersedes the earlier ones of its key: a late frame of an opening
    // that was closed or replaced since does nothing.
    focusFor(key, open, target, wasOpen = false) {
      const token = (this.focusToken[key] = (this.focusToken[key] || 0) + 1);
      if (open) {
        const active = document.activeElement;
        const oldBox = this.focusIn[key];
        const explicitOpener = key === "setup" ? this.setupOpener : null;
        if (key === "setup") this.setupOpener = null;
        const opener = explicitOpener || active;
        if (opener && opener !== document.body && !wasOpen) {
          const href = typeof opener.getAttribute === "function" ? opener.getAttribute("href") : null;
          this.focusBack[key] = { el: opener, href };
        }
        const place = (tries) => {
          if (this.focusToken[key] !== token) return; // closed or replaced meanwhile
          const box = target();
          if (!box || !isShown(box)) { // not drawn yet: wait for the next frame
            if (tries > 0) requestAnimationFrame(() => place(tries - 1));
            return;
          }
          const now = document.activeElement;
          const free = !now || now === document.body || !isShown(now) ||
            now === this.focusBack[key]?.el || (explicitOpener && now === active) ||
            Boolean(wasOpen && oldBox?.contains(now));
          if (!free) return; // the user went to a field meanwhile: never take it away
          box.setAttribute("tabindex", "-1"); // focusable by script, not part of the Tab order
          if (box.classList && box.classList.contains("confirm")) {
            // Name the box by its question, so a screen reader reads it when the focus arrives.
            box.setAttribute("role", "group");
            const question = box.querySelector && box.querySelector("p");
            if (question) box.setAttribute("aria-label", question.textContent);
          }
          box.focus({ preventScroll: true });
          this.focusIn[key] = box; // where the focus was put: if it is still there, it is closing
        };
        this.$nextTick(() => place(5));
      } else {
        this.$nextTick(() => {
          if (this.focusToken[key] === token) this.restoreFocus(key);
        });
      }
    },

    // Never away from where the user is. The title of the page is only where a closed box sends it.
    focusIfLost(el, options) {
      const active = document.activeElement;
      if (!active || active === document.body || !isShown(active) ||
          active === document.querySelector(".pagetitle")) el?.focus(options);
    },

    restoreFocus(key) {
      const saved = this.focusBack[key];
      const box = this.focusIn[key];
      delete this.focusBack[key];
      delete this.focusIn[key];
      if (!saved && !box) return;
      const active = document.activeElement;
      // The closing box can still own focus before the next paint. If the user has moved to
      // another visible element, keep their choice.
      const lost = !active || active === document.body || active.isConnected === false ||
        !isShown(active) || Boolean(box && box.contains(active));
      if (!lost) return;
      let opener = saved?.el;
      if (key === "setup" && this.setupConnectHint) {
        opener = document.querySelector("[data-connect]");
      }
      if (!opener?.isConnected && saved?.href) {
        // The list was drawn again while the box was open; look up the replacement link.
        opener = document.querySelector(`a[href="${CSS.escape(saved.href)}"]`);
      }
      const target = opener?.isConnected && !opener.disabled && isShown(opener)
        ? opener : document.querySelector(".pagetitle");
      if (target?.isConnected && isShown(target)) target.focus();
    },

    onKey(ev) {
      if (ev.repeat || ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const tag = (ev.target && ev.target.tagName || "").toLowerCase();
      if (ev.code === "Space" && !isTextEntry(ev.target)) { // EMERGENCY STOP, always
        ev.preventDefault();
        this.estop();
        return;
      }
      if (this.setupMode()) {
        if (ev.key === "Tab") this.trapSetupFocus(ev);
        if (ev.key === "Escape" && this.setupCanCancel()) {
          ev.preventDefault();
          this.setupCancel();
        }
        return;
      }
      if (isTextEntry(ev.target)) return; // Space types there; other recording shortcuts are suppressed too
      if (this.anyConfirmOpen()) {
        if (ev.key === "Escape") this.closeConfirms(); // Esc cancels an open confirm box
        return;
      }
      const menu = document.querySelector(".menu[open]");
      if (menu) { // its own keys, wherever the focus is: none of them is for a dataset or the recording
        if (ev.key === "Escape") {
          ev.preventDefault();
          menu.open = false;
          menu.firstElementChild.focus();
        }
        return;
      }
      // Focus on the Datasets, Training, Run, Activity or Settings page (including body focus),
      // in a list or an open box is not on the recording: Enter, the arrows and Esc there must not
      // advance, redo or stop an episode.
      if (["datasets", "training", "run", "activity", "settings"].includes(this.page)) return;
      if (ev.target && typeof ev.target.closest === "function" && ev.target.closest(".confirm, .datasets-page, .training-page, .activity-page, .settings-page, table.datasets")) return;
      if (!this.recordingActive()) return;
      // Enter on a focused button or link must activate it (e.g. EMERGENCY STOP), not advance recording.
      if (ev.key === "Enter" && ["button", "a", "summary"].includes(tag)) return;
      if (ev.key === "Enter" || ev.key === "ArrowRight") {
        ev.preventDefault(); // also keeps Enter from clicking a focused button
        this.recordNext();
      } else if (ev.key === "ArrowLeft") {
        ev.preventDefault();
        this.askRerecord();
      } else if (ev.key === "Escape") {
        ev.preventDefault();
        this.askStop(true);
      }
    },
  }, netMixin, controlMixin, recordMixin, datasetsMixin, importMixin, mergeMixin, jobsMixin, accountMixin, trainingMixin, modelsMixin, runMixin, replayMixin, cameraMixin, healthMixin, diagnosticsMixin, doctorMixin, settingsMixin, setupMixin, routerMixin);
}
