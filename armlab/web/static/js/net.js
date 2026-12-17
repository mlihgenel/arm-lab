"use strict";
// The WebSocket (status and heartbeat) and commands.

const RECONNECT_S = [1, 2, 5];
// The heartbeat answers the agent's ~10 Hz status pushes instead of running on its own timer:
// browsers throttle timers in background tabs (Chrome to once a minute after a while), and a
// setInterval ping then went quiet long enough for the agent to drop the socket every ~13 s.
// A failed stop must stay on screen until it is dismissed; E-STOP outranks Stop.
const CRITICAL_COMMANDS = ["estop", "stop"];
const LOG_LIMIT = 50; // entries kept in the activity log
function toastRank(source) { return { estop: 2, stop: 1 }[source] || 0; }
const PING_MS = 500;
const RTT_INTERVAL_MS = 1000;
const RTT_TIMEOUT_MS = 3000;
// Must not be shorter than the agent's client ping timeout (safety.client_ping_timeout_s, 5 s):
// the agent keeps a quiet socket that long, so a shorter client limit only makes the page
// reconnect in a loop. Keep in step with docs/protocol.md.
const STATUS_TIMEOUT_MS = 6000;
const POST_TIMEOUT_MS = 3000;
const ESTOP_TRIES = 3;
const ESTOP_CONFIRM_SHOWN_MS = 4000;
const SUPPORTED_SCHEMA = 1; // protocol `v` this page understands
const COMMAND_RESULT_WAIT_MS = 20000;
let sock = null; // the one live WebSocket (kept outside Alpine's reactive proxy)
let sockSeq = 0;
let lastPingAt = 0; // performance.now() of the last heartbeat sent on `sock`
let logId = 0;
let versionWarned = false;
let panelTab = ""; // Command and socket credential, kept in this page's memory.
const BROWSER_PROOF = "armlab.browser-proof";

function panelFetch(url, options = {}) {
  return fetch(url, {
    ...options,
    headers: { ...options.headers, "X-Armlab-Tab": panelTab },
  });
}

// A protocol reply (a message with a `type`: ack, error, pending) from a response; anything else (an origin refusal,
// a proxy page, a 5xx) becomes an error carrying the real reason.
async function protocolReply(response, label) {
  let body = null;
  try { body = await response.json(); } catch (e) { /* not JSON */ }
  if (typeof body?.type === "string" && (response.ok || body.type === "error")) return body;
  const reason = body?.error || (typeof body?.detail === "string" ? body.detail : "") || `HTTP ${response.status}`;
  return { type: "error", cmd: label, code: "http", message: reason };
}
// The one MJPEG <img> connection, driven imperatively (never via a reactive :src binding) so an
// Alpine re-render can never leave a second stream open.
let camSrc = ""; // URL currently attached to the <img>, "" when detached
let camRetryTimer = null;

const netMixin = {
    async startPanelSession() {
      const ticket = location.hash.startsWith("#pair=") ? location.hash.slice(6) : null;
      if (ticket !== null) history.replaceState(null, "", location.pathname);
      // A separate origin-scoped proof lets a reload get a new tab without sharing control.
      let proof = "";
      try { proof = sessionStorage.getItem(BROWSER_PROOF) || ""; } catch (e) { /* storage unavailable */ }
      try {
        const response = await fetch("/api/session", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Armlab-Browser": proof },
          body: JSON.stringify({ ticket }),
          signal: AbortSignal.timeout(POST_TIMEOUT_MS),
        });
        const result = await response.json();
        if (!response.ok || typeof result.tab !== "string") return false;
        panelTab = result.tab;
        try { sessionStorage.setItem(BROWSER_PROOF, result.proof); } catch (e) { /* current page still works */ }
        this.paired = true;
        return true;
      } catch (e) { return false; }
    },

    async changeControl(action) {
      try {
        const result = await panelFetch(`/api/session/${action}`, {
          method: "POST", signal: AbortSignal.timeout(POST_TIMEOUT_MS),
        });
        if (!result.ok) this.showToast(await refusalReason(result));
      } catch (e) { this.showToast(T.netError); }
    },

    async reconnect() {
      try {
        const result = await panelFetch("/api/status", { signal: AbortSignal.timeout(POST_TIMEOUT_MS) });
        if ([401, 403, 404].includes(result.status)) {
          this.paired = false;
          return;
        }
      } catch (e) { /* Agent or tunnel is down; try the socket again. */ }
      this.open();
    },

    open() {
      // Alpine calls init() by itself; never open a second socket while one is alive.
      if (sock && sock.readyState <= WebSocket.OPEN) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/ws`, ["armlab.v1", panelTab]);
      const mine = ++sockSeq; // handlers of an outdated socket must not touch shared state
      sock = ws;
      let pendingPing = null, lastRttPing = -Infinity, nonce = 0;
      ws.onopen = () => {
        if (mine !== sockSeq) return;
        this.connected = true;
        this.statusTimer = setTimeout(() => ws.close(), STATUS_TIMEOUT_MS);
        ws.send("ping");
        lastPingAt = performance.now();
      };
      ws.onmessage = (ev) => {
        if (mine !== sockSeq) return;
        const now = performance.now();
        const visible = diagnosticsVisible(this);
        if (pendingPing && (!visible || now - pendingPing.at >= RTT_TIMEOUT_MS)) pendingPing = null;
        if (typeof ev.data === "string" && ev.data.startsWith("pong:")) {
          if (pendingPing && ev.data === `pong:${pendingPing.id}`) {
            const rtt = Math.max(0, now - pendingPing.at);
            diagnosticClock.rtt = rtt;
            diagnosticClock.rttAt = now;
            diagnosticHistory.add(now, { rtt, rttAt: now });
            pendingPing = null;
          }
          return;
        }
        let next;
        try { next = JSON.parse(ev.data); } catch (e) { return; }
        if (next?.type !== "status") return;
        if (now - lastPingAt >= PING_MS && ws.readyState === WebSocket.OPEN) {
          // The optional timing ping replaces a heartbeat; hidden and off-page tabs keep plain ping.
          if (visible && !pendingPing && now - lastRttPing >= RTT_INTERVAL_MS) {
            pendingPing = { id: String(++nonce % 1e12), at: now };
            ws.send(`ping:${pendingPing.id}`);
            lastRttPing = now;
          } else ws.send("ping");
          lastPingAt = now;
        }
        this.operator = next.operator === true;
        if (next.v !== undefined && next.v !== SUPPORTED_SCHEMA && !versionWarned) {
          versionWarned = true;
          this.showToast(T.unknownVersion(next.v, SUPPORTED_SCHEMA));
        }
        clearTimeout(this.statusTimer);
        this.statusTimer = setTimeout(() => ws.close(), STATUS_TIMEOUT_MS);
        this.retry = 0;
        const status = this.status;
        const prev = status.state;
        const prevDataset = this.job().dataset;
        const prevToken = this.job().phase_token;
        const wasStale = status.worker_stale;
        const fresh = !this.statusReady || next.seq == null || next.seq !== status.seq || next.t !== status.t;
        recordDiagnosticStatus(next, now, fresh);
        if (fresh) {
          updateTelemetry(next.joints);
          this.status = next;
        } else {
          refreshSnapshot(status, next);
        }
        this.statusReady = true;
        this.followRecording(next.state);
        if (next.worker_stale) {
          if (!wasStale) freezeClock();
        } else {
          updateClock(next.state, next.job || {});
        }
        this.syncCamera();
        if (next.worker_stale || prevToken !== this.job().phase_token) {
          this.rerecordConfirming = false;
          this.stopConfirming = false;
        }
        // Re-record is only valid while recording; close a stale confirm box.
        if (this.phase() !== "recording") this.rerecordConfirming = false;
        if (RECORD_STATES.includes(prev) && !RECORD_STATES.includes(next.state)) {
          this.rerecordConfirming = false;
          this.stopConfirming = false;
        }
        // Finalization can finish after the worker has already entered ERROR or ESTOP.
        if ((prevDataset || null) !== (this.job().dataset || null)) this.loadDatasets();
      };
      ws.onclose = (ev) => {
        if (mine !== sockSeq) return;
        this.addNote(`${T.wsClosed} (${ev.code}${ev.reason ? `: ${ev.reason}` : ""})`);
        resetDiagnosticConnection();
        this.connected = false;
        this.operator = false;
        this.statusReady = false;
        clearTimeout(this.statusTimer);
        freezeClock();
        this.closeConfirms();
        this.syncCamera();
        const delay = RECONNECT_S[Math.min(this.retry, RECONNECT_S.length - 1)];
        this.retry += 1;
        setTimeout(() => this.reconnect(), delay * 1000);
      };
      ws.onerror = () => ws.close();
    },

    allowed(type) {
      if (ALWAYS_ALLOWED.includes(type)) return true;
      if (!this.operator || !this.statusReady || this.status.worker_stale || this.pendingCommand) return false;
      return (ALLOWED[this.status.state] || []).includes(type);
    },

    // POST a fast-path command; true when the agent acknowledged it.
    async post(url, body, label, { quiet = false } = {}) {
      let m;
      try {
        const r = await panelFetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: body === undefined ? undefined : JSON.stringify(body),
          signal: AbortSignal.timeout(POST_TIMEOUT_MS),
        });
        m = await protocolReply(r, label);
        // Anything but a plain ack or error is no confirmation: never show it as one.
        if (m.type !== "ack" && m.type !== "error") {
          m = { type: "error", cmd: label, code: "unknown", message: T.cmdUnknown };
        }
      } catch (e) {
        m = { type: "error", cmd: label, code: "net", message: T.netError };
      }
      this.addLog(m, label, { quiet });
      return m.type === "ack";
    },

    async cmd(type, args = {}) {
      if (!this.allowed(type)) return;
      if (["record_next", "record_rerecord", "record_stop"].includes(type)) {
        const token = this.job().phase_token;
        if (token) args = { ...args, expected_phase_token: token };
      }
      const requestId = Array.from(crypto.getRandomValues(new Uint8Array(16)),
        (byte) => byte.toString(16).padStart(2, "0")).join("");
      this.pendingCommand = type;
      try {
        let result;
        try {
          const response = await panelFetch("/api/cmd", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ type, args, v: 1, request_id: requestId }),
            signal: AbortSignal.timeout(4000),
          });
          result = await protocolReply(response, type);
          // A refusal without a protocol body (403, 5xx) shows its reason; only a dropped
          // connection falls through to polling for the result.
        } catch (e) { /* The server may have accepted the command before the connection dropped. */ }
        if (result?.type !== "ack" && result?.type !== "error") {
          result = await this.waitForCommandResult(requestId);
        }
        this.addLog(result || { type: "error", code: "unknown", message: T.cmdUnknown }, type);
      } finally {
        this.pendingCommand = null;
      }
    },

    async waitForCommandResult(requestId) {
      const deadline = performance.now() + COMMAND_RESULT_WAIT_MS;
      while (performance.now() < deadline) {
        try {
          const response = await panelFetch(`/api/cmd/${requestId}`, { signal: AbortSignal.timeout(2000) });
          if (response.status === 401 || response.status === 404) return null;
          if (response.ok) {
            const result = await response.json();
            if (result.type === "ack" || result.type === "error") return result;
          }
        } catch (e) { /* Retry the read when the tunnel comes back. */ }
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
      return null;
    },

    // E-STOP is retried (bounded) until the agent confirms it; the bar shows the delivery state.
    async estop() {
      if (this.estopState === "sending") return;
      this.estopState = "sending";
      clearTimeout(this.estopTimer);
      let done = false;
      // Every attempt is logged; the screen shows only how the whole sequence ended.
      for (let i = 0; i < ESTOP_TRIES && !done; i++) {
        done = await this.post("/api/estop", undefined, "estop", { quiet: true });
      }
      if (done) this.dismissToastFrom("estop");
      else if (this.lastErrors.estop) {
        this.showToast(this.lastErrors.estop, { sticky: true, source: "estop", logged: true });
      }
      this.estopState = done ? "confirmed" : "failed";
      if (done) this.estopTimer = setTimeout(() => { this.estopState = ""; }, ESTOP_CONFIRM_SHOWN_MS);
    },
    estopText() {
      return { sending: T.estopSending, confirmed: T.estopConfirmed, failed: T.estopFailed }[this.estopState] || "";
    },

    // Fast-path stop: hold in place (torque stays on) -> IDLE; also aborts PARKING. During a
    // recording it discards the episode in progress and finalizes the dataset.
    async stop() {
      const ok = await this.post("/api/stop", undefined, "stop");
      if (ok) this.dismissToastFrom("stop");
      return ok;
    },
    stopEnabled() {
      return ["TELEOP", "PARKING", ...RECORD_STATES].includes(this.status.state);
    },
    stopTitle() { return RECORD_STATES.includes(this.status.state) ? T.stopRecordingTitle : ""; },
    stopLabel() { return this.phase() === "recording" ? T.stopDiscard : T.stop; },

    addLog(m, label, { quiet = false } = {}) {
      const time = new Date().toLocaleTimeString("en-GB");
      const cmd = m.cmd || label;
      if (m.type === "error") {
        const why = T.errors[m.code] ? ` — ${T.errors[m.code]}${m.message ? "." : ""}` : "";
        const text = `${T.errorPrefix}: ${cmd} (${m.code})${why} ${m.message || ""}`.trim();
        const top = this.log[0];
        if (top && top.kind === "error" && top.text === text) {
          top.count = (top.count || 1) + 1;  // the same error again: one line with a counter
          top.time = time;
        } else {
          this.log.unshift({ id: ++logId, kind: "error", time, text, count: 1 });
        }
        this.lastErrors[cmd] = text;
        // A failed stop is the one command error that must stay until the operator has seen it.
        if (!quiet) {
          this.showToast(text, { sticky: CRITICAL_COMMANDS.includes(cmd), source: cmd, logged: true });
        }
      } else {
        this.log.unshift({ id: ++logId, kind: "ack", time, text: `${cmd} ${T.ok}` });
      }
      if (this.log.length > LOG_LIMIT) this.log.pop();
    },

    addNote(text) {
      this.log.unshift({ id: ++logId, kind: "info", time: new Date().toLocaleTimeString("en-GB"), text });
      if (this.log.length > LOG_LIMIT) this.log.pop();
    },

    showToast(text, { sticky = false, source = "", logged = false } = {}) {
      // A passing message, or a less urgent stop result, must not hide a critical one: it goes to
      // the log instead, so nothing is lost.
      if (this.toastSticky && !(sticky && toastRank(source) >= toastRank(this.toastSource))) {
        if (!logged) this.addNote(text);
        return;
      }
      this.toastSticky = sticky;
      const again = this.toast === text;
      this.toastCount = again ? (this.toastCount || 1) + 1 : 1;
      this.toast = text;
      this.toastSource = source;
      clearTimeout(this.toastTimer);
      if (!sticky) this.toastTimer = setTimeout(() => { this.dismissToast(); }, 5000);
    },
    dismissToast() {
      this.toast = ""; this.toastCount = 0; this.toastSticky = false; this.toastSource = "";
      clearTimeout(this.toastTimer);
    },
    // A command that now succeeded clears its own earlier failure (a stop that finally worked).
    dismissToastFrom(source) {
      if (this.toastSticky && CRITICAL_COMMANDS.includes(this.toastSource) &&
          toastRank(source) >= toastRank(this.toastSource)) this.dismissToast();
    },
};
