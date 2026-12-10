"use strict";
// The WebSocket (status and heartbeat) and commands.

const RECONNECT_S = [1, 2, 5];
// The heartbeat answers the agent's ~10 Hz status pushes instead of running on its own timer:
// browsers throttle timers in background tabs (Chrome to once a minute after a while), and a
// setInterval ping then went quiet long enough for the agent to drop the socket every ~13 s.
const PING_MS = 500;
const STATUS_TIMEOUT_MS = 2000;
const COMMAND_RESULT_WAIT_MS = 20000;
let sock = null; // the one live WebSocket (kept outside Alpine's reactive proxy)
let sockSeq = 0;
let lastPingAt = 0; // performance.now() of the last heartbeat sent on `sock`
let logId = 0;
// The one MJPEG <img> connection, driven imperatively (never via a reactive :src binding) so an
// Alpine re-render can never leave a second stream open.
let camSrc = ""; // URL currently attached to the <img>, "" when detached
let camRetryTimer = null;

const netMixin = {
    open() {
      // Alpine calls init() by itself; never open a second socket while one is alive.
      if (sock && sock.readyState <= WebSocket.OPEN) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      const ws = new WebSocket(`${proto}://${location.host}/ws`);
      const mine = ++sockSeq; // handlers of an outdated socket must not touch shared state
      sock = ws;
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
        if (now - lastPingAt >= PING_MS && ws.readyState === WebSocket.OPEN) {
          ws.send("ping");
          lastPingAt = now;
        }
        let next;
        try { next = JSON.parse(ev.data); } catch (e) { return; }
        if (next?.type !== "status") return;
        clearTimeout(this.statusTimer);
        this.statusTimer = setTimeout(() => ws.close(), STATUS_TIMEOUT_MS);
        this.retry = 0;
        const status = this.status;
        const prev = status.state;
        const prevDataset = this.job().dataset;
        const prevToken = this.job().phase_token;
        const wasStale = status.worker_stale;
        if (next.seq == null || next.seq !== status.seq) {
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
      ws.onclose = () => {
        if (mine !== sockSeq) return;
        this.connected = false;
        this.statusReady = false;
        clearTimeout(this.statusTimer);
        freezeClock();
        this.closeConfirms();
        this.syncCamera();
        const delay = RECONNECT_S[Math.min(this.retry, RECONNECT_S.length - 1)];
        this.retry += 1;
        setTimeout(() => this.open(), delay * 1000);
      };
      ws.onerror = () => ws.close();
    },

    allowed(type) {
      if (ALWAYS_ALLOWED.includes(type)) return true;
      if (!this.statusReady || this.status.worker_stale || this.pendingCommand) return false;
      return (ALLOWED[this.status.state] || []).includes(type);
    },

    async post(url, body, label) {
      try {
        const r = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: body === undefined ? undefined : JSON.stringify(body),
        });
        const m = await r.json();
        this.addLog(m, label);
      } catch (e) {
        this.addLog({ type: "error", cmd: label, code: "net", message: T.netError }, label);
      }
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
          const response = await fetch("/api/cmd", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ type, args, v: 1, request_id: requestId }),
            signal: AbortSignal.timeout(4000),
          });
          result = await response.json();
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
          const response = await fetch(`/api/cmd/${requestId}`, { signal: AbortSignal.timeout(2000) });
          if (response.status === 404) return null;
          if (response.ok) {
            const result = await response.json();
            if (result.type === "ack" || result.type === "error") return result;
          }
        } catch (e) { /* Retry the read when the tunnel comes back. */ }
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
      return null;
    },

    estop() {
      return this.post("/api/estop", undefined, "estop");
    },

    // Fast-path stop: hold in place (torque stays on) -> IDLE; also aborts PARKING. During a
    // recording it discards the episode in progress and finalizes the dataset.
    stop() {
      return this.post("/api/stop", undefined, "stop");
    },
    stopEnabled() {
      return ["TELEOP", "PARKING", ...RECORD_STATES].includes(this.status.state);
    },
    stopTitle() { return RECORD_STATES.includes(this.status.state) ? T.stopRecordingTitle : ""; },
    stopLabel() { return this.phase() === "recording" ? T.stopDiscard : T.stop; },

    addLog(m, label) {
      const id = ++logId;
      const time = new Date().toLocaleTimeString("en-GB");
      const cmd = m.cmd || label;
      if (m.type === "error") {
        const why = T.errors[m.code] ? ` — ${T.errors[m.code]}` : "";
        const text = `${T.errorPrefix}: ${cmd} (${m.code})${why} ${m.message || ""}`.trim();
        this.log.unshift({ id, kind: "error", time, text });
        this.showToast(text);
      } else {
        this.log.unshift({ id, kind: "ack", time, text: `${cmd} ${T.ok}` });
      }
      if (this.log.length > 50) this.log.pop();
    },

    showToast(text) {
      this.toast = text;
      clearTimeout(this.toastTimer);
      this.toastTimer = setTimeout(() => { this.toast = ""; }, 5000);
    },
};
