"use strict";
// The MJPEG preview (one <img>, driven imperatively).

const cameraMixin = {
    // --- camera preview -------------------------------------------------------------------
    previewMode() {
      const p = (this.status.camera || {}).preview;
      return PREVIEW_MODES.includes(p) ? p : "off";
    },
    cameraReachable() {
      return this.connected && !["DISCONNECTED", "CONNECTING"].includes(this.status.state);
    },
    camWanted() {
      return this.cameraShown() && !this.setupMode() && !this.status.transitioning && this.cameraReachable() && this.previewMode() !== "off" &&
        !this.status.worker_stale && !this.status.camera?.preview_stale &&
        // a stream keeps one of the browser's few connections: a tab nobody sees gives it back
        !document.hidden;
    },

    // Attach/detach the MJPEG stream to match the current state; idempotent, called on every
    // status message and WS open/close. A detach always precedes the next attach, so a fresh
    // cache-busting URL is used after a WS reconnect, DISCONNECTED -> connected or off -> on.
    syncCamera() {
      if (!this.camWanted()) {
        clearTimeout(camRetryTimer);
        camRetryTimer = null;
        this.camError = false;
        this.detachCamera();
        return;
      }
      if (camSrc || camRetryTimer) return; // already streaming, or waiting to retry
      this.attachCamera();
    },
    attachCamera() {
      const img = this.$refs.cam;
      if (!img) return;
      camSrc = `${STREAM_URL}?t=${Date.now()}`;
      img.src = camSrc;
      this.camLive = true;
    },
    detachCamera() {
      const img = this.$refs.cam;
      if (img) img.removeAttribute("src"); // closes the HTTP connection
      camSrc = "";
      this.camLive = false;
    },
    onCameraLoad() {
      if (camSrc) this.camError = false;
    },
    onCameraError(ev) {
      // Ignore errors of an outdated or already-detached URL.
      if (!camSrc || !ev.target.src || !ev.target.src.endsWith(camSrc)) return;
      this.camError = true;
      this.detachCamera();
      clearTimeout(camRetryTimer);
      camRetryTimer = setTimeout(() => {
        camRetryTimer = null;
        this.syncCamera();
      }, CAM_RETRY_MS);
    },
    cameraPlaceholder() {
      if (!this.cameraReachable()) return T.camNotConnected;
      if (this.previewMode() === "off") return T.camOff;
      if (this.status.worker_stale || this.status.camera?.preview_stale) return T.camStale;
      if (this.camError) return T.camNoFrame;
      return "";
    },
    previewChoice() {
      const mode = this.previewMode();
      if (mode === "off") return "off";
      if (mode === "low") return "2";
      const fps = (this.status.camera || {}).preview_fps;
      return typeof fps === "number" ? String(Math.round(fps)) : "";
    },
    setPreview(choice) {
      if (choice.key === this.previewChoice()) return;
      const args = { mode: choice.mode };
      if (choice.fps) args.fps = choice.fps;
      this.cmd("preview_set", args);
    },
    previewView() {
      return this.status.camera?.preview_view || (this.status.sim || this.cfg?.sim ? "table" : "recorded");
    },
    setPreviewView(view) {
      if (this.allowed("preview_set") && view !== this.previewView()) this.cmd("preview_set", { view });
    },
    previewAngle() {
      return this.status.camera?.preview_angle || "behind";
    },
    setPreviewAngle(angle) {
      if (this.allowed("preview_set") && angle !== this.previewAngle()) this.cmd("preview_set", { angle });
    },
    previewWidth() {
      return (this.status.camera || {}).preview_width ?? null;
    },
    setPreviewWidth(width) {
      if (width !== this.previewWidth()) this.cmd("preview_set", { width });
    },
    cpuText() {
      const h = this.status.host || {};
      if (typeof h.cpu_agent_pct !== "number") return `${T.cpuAgent} ${T.none}`;
      const pct = (v) => typeof v === "number" ? `%${Math.round(v)}` : T.none;
      const cores = h.cpu_cores ? ` · ${h.cpu_cores} ${T.cpuCores}` : "";
      return `${T.cpuAgent} ${pct(h.cpu_agent_pct)} · ${T.cpuDevice} ${pct(h.cpu_total_pct)}${cores}`;
    },
    previewText() {
      const c = this.status.camera || {};
      const fps = typeof c.fps === "number" ? c.fps.toFixed(1) : T.none;
      const age = (value) => typeof value === "number" ? `${Math.round(value)} ms` : T.none;
      return `${T.previewLabel} ${fps} FPS · ${T.frameAge} ${age(this.previewView() === "table" ? c.preview_capture_age_ms : c.age_ms)} · ` +
        `${T.previewAge} ${age(c.preview_age_ms)}`;
    },
    // Every configured camera by name, so a lost second camera is named (shown with 2 or more).
    cameraKeys() { return Object.keys(this.status.cameras || {}); },
    recordPreviewWarning() {
      return this.cameraReachable() && (this.status.camera?.problem || this.camError ||
        (this.previewMode() !== "off" && this.status.camera?.preview_stale));
    },
    recordCameraWarnings() {
      return this.cameraKeys().filter((key) => {
        const c = this.status.cameras[key];
        return c.problem || c.ready === false;
      });
    },
    cameraChip(key) {
      const c = (this.status.cameras || {})[key] || {};
      const state = c.problem ? T.camNoFrames
        : typeof c.age_ms === "number" ? `${Math.round(c.age_ms)} ms` : T.none;
      return `${key}${c.primary && this.previewView() === "recorded" ? ` (${T.camPreviewMark})` : ""}: ${state}`;
    },
    openSnapshot() {
      window.open(`${SNAPSHOT_URL}?t=${Date.now()}`, "_blank");
    },
};
