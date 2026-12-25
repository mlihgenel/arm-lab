import { ApiError, api, tabToken } from "./http";
import type { PanelStatus } from "./types.gen";

const RECONNECT_S = [1, 2, 5];
// The heartbeat answers the agent's ~10 Hz status instead of running on a timer: browsers
// throttle timers in background tabs, and the agent then dropped the socket.
const PING_MS = 500;
const KEPT_PINGS = 20;
// Not shorter than the agent's ping timeout (safety.client_ping_timeout_s): see docs/protocol.md.
const SILENCE_MS = 6000;

interface Handlers {
  onStatus: (status: PanelStatus) => void;
  onLost: () => void;
  onRefused: () => void; // the agent does not know this tab (any more): no further attempts
  onRoundTrip?: (ms: number) => void;
}

/** The one `/ws` socket: status and heartbeat. Connects again by itself; returns a stop. */
export function connectStatus({ onStatus, onLost, onRefused, onRoundTrip }: Handlers): () => void {
  let socket: WebSocket | null = null;
  let retry = 0;
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | undefined;

  function open() {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const mine = new WebSocket(`${scheme}://${location.host}/ws`, ["armlab.v1", tabToken()]);
    socket = mine;
    let silence: ReturnType<typeof setTimeout> | undefined;
    let pinged = 0, asked = 0;
    const waiting = new Map<string, number>(); // questions without an answer; the agent leaves some out
    const heard = () => {
      clearTimeout(silence);
      silence = setTimeout(() => lost(), SILENCE_MS);
    };
    const ping = () => {
      pinged = performance.now();
      mine.send(`ping:${++asked}`);
      waiting.set(`pong:${asked}`, pinged);
      waiting.delete(`pong:${asked - KEPT_PINGS}`);
    };
    // Also called by the timer: close() of a dead connection reports it only much later.
    const lost = () => {
      clearTimeout(silence);
      if (socket !== mine) return;
      socket = null;
      mine.close();
      if (stopped) return;
      onLost();
      timer = setTimeout(again, RECONNECT_S[Math.min(retry++, RECONNECT_S.length - 1)]! * 1000);
    };
    heard();
    mine.onopen = () => { heard(); ping(); };
    mine.onmessage = ({ data }) => {
      if (socket !== mine) return;
      const since = waiting.get(data);
      if (since !== undefined) {
        waiting.clear(); // older ones were left out
        onRoundTrip?.(performance.now() - since);
        return;
      }
      let next: PanelStatus;
      try { next = JSON.parse(data); } catch { return; }
      if (next?.type !== "status") return;
      heard();
      retry = 0;
      if (performance.now() - pinged >= PING_MS && mine.readyState === WebSocket.OPEN) ping();
      onStatus(next);
    };
    mine.onclose = lost;
    mine.onerror = lost;
  }

  async function again() {
    try { await api("/api/status"); } catch (error) {
      if ([401, 403, 404].includes((error as ApiError).status)) {
        if (!stopped) onRefused();
        return;
      }
      // the agent or the tunnel is down: the socket tells when it is back
    }
    if (!stopped) open();
  }

  open();
  return () => {
    stopped = true;
    clearTimeout(timer);
    const last = socket;
    socket = null;
    last?.close();
  };
}
