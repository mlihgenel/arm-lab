// Helpers for tests: an agent status and answers of the agent.
import type { PanelStatus } from "../api/types.gen";
import { emptyPanel, usePanel } from "../state/panel";

export function status(over: Partial<PanelStatus> = {}): PanelStatus {
  return {
    type: "status", v: 1, state: "IDLE", mode: "run", sim: true, transitioning: false,
    generation: 1, worker_stale: false, operator: true, control_free: false, ...over,
  } as PanelStatus;
}
export function resetPanel(over: Partial<PanelStatus> | null = {}) {
  usePanel.setState({
    ...emptyPanel, access: "open", link: over ? "open" : "connecting", status: over && status(over),
  });
}
export const json = (body: unknown, code = 200) => new Response(JSON.stringify(body), { status: code });
export const ack = (cmd: string) => json({ type: "ack", v: 1, id: "1", cmd, t: 0 });

export function screenWidth(width: number) {
  globalThis.matchMedia = ((query: string) => {
    const least = /min-width:\s*(\d+)px/.exec(query);
    return {
      media: query, matches: least ? width >= Number(least[1]) : false,
      addEventListener() {}, removeEventListener() {},
    };
  }) as unknown as typeof matchMedia;
}
