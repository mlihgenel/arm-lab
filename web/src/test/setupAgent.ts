// A setup agent for tests: one USB port for each arm, and answers that a test can change.
import { vi } from "vitest";
import type { CalibFile, Ports, Role } from "../state/setupRules";
import { json, robot } from "./panel";

export const port = (name: string) => ({ device: `/dev/${name}`, serial: `S${name}`, description: "USB serial" });
export const found = (name: string, width: number) => ({ name, path: `/dev/${name}`, width, height: 480, fps: 30, fourcc: "MJPG", label: "Webcam", image: "data:image/jpeg;base64,AA==", lerobot: { ok: true, error: null } });
export const files = (...all: [string, boolean][]): CalibFile[] => all.map(([id, match]) => ({ id, match, path: `/calib/${id}.json`, sha256: `sha-${id}`, error: null, differs: match ? 0 : 3, source: "lerobot", in_place: true }));
export const profile = { name: "lab", robot: { id: "f7" }, teleop: { id: "l7" }, calibration_dir: "/data/calib", cameras: { front: { path: "/dev/video0", width: 640, height: 480, fps: 30 } } };

export function setupAgent() {
  const agent = {
    posts: [] as { path: string; body: Record<string, unknown> | undefined }[], refuse: {} as Record<string, string>, lost: [] as string[], // no answer comes from these
    answer: {} as Record<string, unknown>,
    ports: { ports: [port("f"), port("l")], roles: {}, pending: null, removed: {} } as Ports, found: [] as object[],
    checks: { follower: files(["old", false]), leader: files(["old", false]) } as Record<Role, CalibFile[]>, calibrating: { ok: true, state: "idle" } as Record<string, unknown>,
  };
  const identify = ({ role, step }: { role: Role; step: string }) => {
    const { ports } = agent, own = port(role[0]!);
    if (step === "start") agent.ports = { ...ports, pending: role };
    if (step === "removed") agent.ports = { ...ports, removed: { [role]: own } };
    if (step === "returned") agent.ports = { ...ports, pending: null, removed: {}, roles: { ...ports.roles, [role]: own } };
    return agent.ports;
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const path = url.split("?")[0]!, body = options?.body ? JSON.parse(options.body as string) : undefined;
    if (options?.method === "POST") agent.posts.push({ path, body });
    if (path === "/api/robot") return json(robot);
    if (agent.lost.includes(path)) throw new TypeError("Failed to fetch");
    if (agent.refuse[path]) return json({ ok: false, error: agent.refuse[path] }, 400);
    const known: Record<string, () => unknown> = {
      "/api/setup/ports": () => agent.ports, "/api/setup/ports/identify": () => identify(body), "/api/setup/ports/reset": () => (agent.ports = { ...agent.ports, roles: {}, pending: null, removed: {} }),
      "/api/setup/cameras": () => ({ found: ["/dev/video0"], hint: null, max: 6 }), "/api/setup/cameras/find": () => ({ found: agent.found, errors: [] }),
      "/api/setup/calibration": () => ({ dir: "/calib", extra: [], follower: ["old"], leader: ["old"] }), "/api/setup/calibration/dirs": () => ({ dir: "/calib", extra: [body.path], follower: ["old"], leader: ["old"] }),
      "/api/setup/calibration/span": () => ({ warnings: [] }), "/api/setup/devices": () => ({ devices: [], default: null }), "/api/setup/calibrate/status": () => agent.calibrating,
      "/api/setup/calibration/check": () => { const list = agent.checks[body.role as Role]; return { files: list, matches: list.filter(({ match }) => match).map(({ id }) => id) }; },
    };
    const answer = agent.answer[path] ?? known[path]?.() ?? {};
    return json({ ok: true, ...answer as object });
  }));
  return agent;
}
export type FakeSetup = ReturnType<typeof setupAgent>;
