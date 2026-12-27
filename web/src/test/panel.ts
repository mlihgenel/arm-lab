// Helpers for tests: an agent status and answers of the agent.
import type { PanelStatus } from "../api/types.gen";
import { emptyPanel, usePanel } from "../state/panel";

export function status(over: { [K in keyof PanelStatus]?: Partial<PanelStatus[K]> } = {}): PanelStatus {
  return {
    type: "status", v: 1, state: "IDLE", mode: "run", sim: false, sim_scene: null, sim_gripper_turn: null,
    transitioning: false, generation: 1, worker_stale: false, stops: 0, mock: false, operator: true, control_free: false, hz: 60,
    failure_hint: null, message: null, temp_c: {}, voltage_v: {}, movable: {}, ports: {}, calibration: {}, cameras: {}, job: {},
    camera: { preview: "normal", preview_view: "recorded", preview_stale: false, fps: 30, problem: null },
    rest: { available: true, valid: true, positions: {} }, replay: { id: null },
    assistant: { allowed: false, grant: null, moving: null, call: null, ended: null, message: null }, ...over,
  } as PanelStatus;
}
export const front = { front: { primary: true, age_ms: 10, problem: null, ready: true, preview_fps: null, source: null, size: null } };
export const robot = {
  kind: "so101", title: "SO-101", model3d: null, can: ["sim"],
  joints: [
    { name: "pan", title: "Shoulder pan", group: "arm", unit: "deg" },
    { name: "jaw", title: "Gripper", group: "gripper", unit: "percent" },
  ],
};
export function resetPanel(over: Parameters<typeof status>[0] | null = {}) {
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
