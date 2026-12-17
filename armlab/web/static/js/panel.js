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
    SETUP_STEPS,
    theme: typeof storedTheme === "function" ? storedTheme() : "auto",
    THEMES: typeof THEMES === "undefined" ? [] : THEMES,
    page: "control",
    selected: null, // dataset open in the drawer
    deleteConfirm: null, // dataset ID waiting for "move to trash"
    focusBack: {}, // where the keyboard focus returns when a confirm box or the drawer closes
    focusIn: {}, // the box the focus was moved into, per key
    focusToken: {}, // counts the open/close events of a key, so late frames can tell they are stale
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
      this.$watch(() => this.confirmKey(), (now, was) =>
        this.focusFor("confirm", Boolean(now), () => this.visibleConfirm(), Boolean(was)));
      this.$watch(() => this.selectedDataset()?.id || "", (now, was) =>
        this.focusFor("drawer", Boolean(now), () => document.querySelector(".drawer"), Boolean(was)));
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

    // --- keyboard focus around confirm boxes and the dataset drawer ---------------------------
    // Opening one moves the focus into it (a screen reader reads its question, Tab reaches its
    // buttons); closing it, by a button, Esc or a status change, gives the focus back to what
    // opened it. Without that a keyboard user lands on <body> and has to Tab from the top.
    visibleConfirm() {
      return Array.from(document.querySelectorAll(".confirm")).find(isShown) || null;
    },

    // ``wasOpen``: the box was already open and another took its place (the opener stays the
    // first one). Each call supersedes the earlier ones of its key: a late frame of an opening
    // that was closed or replaced since does nothing.
    focusFor(key, open, target, wasOpen = false) {
      const token = (this.focusToken[key] = (this.focusToken[key] || 0) + 1);
      if (open) {
        const active = document.activeElement;
        if (!wasOpen && active && active !== document.body) {
          const href = typeof active.getAttribute === "function" ? active.getAttribute("href") : null;
          this.focusBack[key] = { el: active, href };
        }
        const place = (tries) => {
          if (this.focusToken[key] !== token) return; // closed or replaced meanwhile
          const box = target();
          if (!box || !isShown(box)) { // not drawn yet: wait for the next frame
            if (tries > 0) requestAnimationFrame(() => place(tries - 1));
            return;
          }
          const now = document.activeElement;
          const free = !now || now === document.body || !isShown(now) || now === (this.focusBack[key] || {}).el;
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
        this.$nextTick(() => this.restoreFocus(key));
      }
    },

    restoreFocus(key) {
      const saved = this.focusBack[key];
      const box = this.focusIn[key];
      delete this.focusBack[key];
      delete this.focusIn[key];
      if (!saved) return;
      let opener = saved.el;
      if (!opener.isConnected && saved.href) {
        // The list was drawn again while the drawer was open: the same link is a new element.
        opener = document.querySelector(`a[href="${CSS.escape(saved.href)}"]`) || opener;
      }
      if (!opener || !opener.isConnected || opener.disabled || !isShown(opener)) return;
      const active = document.activeElement;
      // The element that was just hidden is still document.activeElement until the next paint,
      // and the box that is closing may not be hidden yet: focus still in it, or on something
      // not shown, is lost focus. Focus on anything else is where the user went.
      const lost =
        !active || active === document.body || !isShown(active) ||
        Boolean(box && box.contains(active));
      if (!lost) return;
      opener.focus();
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
      // Focus inside the dataset drawer (or an open box) is not on the recording: Enter, the
      // arrows and Esc there must not advance, redo or stop an episode.
      if (ev.target && typeof ev.target.closest === "function" && ev.target.closest(".drawer, .confirm")) return;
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
  }, netMixin, controlMixin, recordMixin, datasetsMixin, jobsMixin, cameraMixin, healthMixin, diagnosticsMixin, setupMixin, routerMixin);
}
