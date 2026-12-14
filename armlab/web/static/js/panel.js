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
    statusReady: false,
    pendingCommand: null,
    log: [],
    estopState: "", // "" | sending | confirmed | failed
    estopTimer: null,
    toast: "",
    toastCount: 0,
    lastErrors: {},
    confirming: false,
    restSaveConfirming: false,
    calibConfirmArm: null, // "both" | "follower" | "leader" while the confirm box is open
    rerecordConfirming: false,
    stopConfirming: false,
    audioOn: audioEnabled,
    form: loadForm(),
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
    T,
    PREVIEW_CHOICES,
    PREVIEW_WIDTHS,
    theme: typeof storedTheme === "function" ? storedTheme() : "auto",
    THEMES: typeof THEMES === "undefined" ? [] : THEMES,
    page: "control",
    selected: null, // dataset open in the drawer
    deleteConfirm: null, // dataset ID waiting for "move to trash"
    deleteError: "",
    episodesToDelete: "",
    jobs: [],
    jobsError: false,
    jobsTimer: null,
    jobsLoop: 0, // generation of the polling loop; older loops stop
    jobLogError: "",
    jobActionError: "",
    jobLog: null, // {id, text} of the opened log
    upload: null, // the drawer's Hugging Face form
    targets: [], // computers to send datasets to (targets.yaml)
    sendTarget: "",
    transferReview: null,
    transferChecking: false,
    routed: false,

    setTheme(theme) {
      this.theme = theme;
      applyTheme(theme);
    },

    async init() {
      this.$watch(() => this.tabTitle(), (title) => { document.title = title; });
      document.title = this.tabTitle();
      const paired = await this.startPanelSession();
      this.pairingPending = false;
      if (paired) {
        this.route();
        this.open();
        this.loadDatasets();
        this.loadConfig();
      }
      if (!rafStarted) {
        rafStarted = true;
        requestAnimationFrame(renderFrame);
        // Browsers only allow audio after a user gesture: create/resume the context on the first one.
        window.addEventListener("pointerdown", ensureAudio, { capture: true });
        window.addEventListener("keydown", ensureAudio, { capture: true });
      }
    },

    onKey(ev) {
      if (ev.repeat || ev.ctrlKey || ev.metaKey || ev.altKey) return;
      const tag = (ev.target && ev.target.tagName || "").toLowerCase();
      if (isTextEntry(ev.target)) return; // Space types there; select, checkbox and button focus still stop
      if (ev.code === "Space") { // EMERGENCY STOP, always
        ev.preventDefault();
        this.estop();
        return;
      }
      if (this.anyConfirmOpen()) {
        if (ev.key === "Escape") this.closeConfirms(); // Esc cancels an open confirm box
        return;
      }
      if (ev.key === "Escape" && this.selected) {
        this.closeDataset();
        return;
      }
      if (!this.recordingActive()) return;
      // Enter on a focused button or link must activate it (e.g. EMERGENCY STOP), not advance recording.
      if (ev.key === "Enter" && (tag === "button" || tag === "a")) return;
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
  }, netMixin, controlMixin, recordMixin, datasetsMixin, jobsMixin, cameraMixin, healthMixin, routerMixin);
}
