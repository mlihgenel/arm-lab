import { create } from "zustand";
import { api } from "../api/http";
import { command } from "./arm";
import type { Config } from "./config";
import { text } from "../text/en";
import { usePanel } from "./panel";
import {
  busy, camerasToSave, canPreview, nextWhy, ROLES, savedName, STEPS,
  type CalibFile, type Camera, type Check, type Device, type Files, type Ports, type Role, type SetupState, type Step,
} from "./setupRules";

// The setup of a device: what was found so far, and the requests that find it. Nothing here moves
// an arm, and nothing takes control from another tab: without control only reading works.
const perArm = <T>(value: T) => ({ follower: value, leader: value });
const nothing: SetupState = {
  generation: null, step: "ports", rerun: false, leavable: false, exit: "", limp: false, error: "", ports: [], roles: {}, pending: null, removed: {}, portError: perArm(""), portBusy: false,
  cameras: [], known: [], most: 6, cameraHint: "", finding: false, findDone: false, findErrors: [],
  files: { dir: "", extra: [], follower: [], leader: [] }, ids: perArm(""), checks: perArm<Check | null>(null), checking: perArm(false), checkError: perArm(""), writing: perArm(false), folderError: "", span: [],
  devices: [], mode: "new", name: "so101", updateName: "", folder: "", saving: false,
};
export const useSetup = create<SetupState>(() => nothing);
const get = useSetup.getState;
export const setSetup = (change: Partial<SetupState>) => useSetup.setState(change);
export type Entered = Pick<Config, "generation" | "mode" | "setup_cancel" | "setup_profile" | "setup_id">;

let session = 0, keys = 0, setupId: string | undefined;
let unread = new Map<string, () => Promise<void>>(), unreadWhy = "";
export function resetSetup() { session++; unread = new Map(); unreadWhy = ""; useSetup.setState(nothing, true); }

/** Only the tab in control works on a running setup. */
export function setupLocked(): boolean {
  const { link, status } = usePanel.getState();
  return link !== "open" || !status?.operator || status.worker_stale || status.transitioning || status.mode !== "setup" || get().exit !== "";
}
/** Sends a change; null when it may not be sent, or when its setup is over as the answer comes. */
async function send<T>(path: string, body: unknown, timeout: number, failed: (why: string) => void): Promise<T | null> {
  if (setupLocked()) return null;
  const mine = session;
  try {
    const answer = await api<T>(`/api/setup/${path}`, { method: "POST", body, timeout });
    return mine === session ? answer : null;
  } catch (error) {
    if (mine === session) failed((error as Error).message);
    return null;
  }
}
/** `again`: what asks for it once more when it could not be read, see readUnread. */
async function read<T>(path: string, again: () => Promise<void>): Promise<T | null> {
  const mine = session;
  try {
    const answer = await api<T>(`/api/setup/${path}`, { timeout: 20_000 });
    if (mine !== session) return null;
    unread.delete(path);
    if (!unread.size && unreadWhy && get().error === unreadWhy) setSetup({ error: "" });
    return answer;
  } catch (error) {
    if (mine !== session) return null;
    unread.set(path, again); unreadWhy = (error as Error).message;
    setSetup({ error: unreadWhy });
    return null;
  }
}
/** A page that is loaded again can ask before the agent has let go of the tab from before: that is refused. */
export async function readUnread() {
  if (!setupLocked()) await Promise.all([...unread.values()].map((again) => again()));
}
const arm = <K extends "portError" | "ids" | "checks" | "checking" | "checkError" | "writing">(key: K, role: Role, value: SetupState[K][Role]) =>
  setSetup({ [key]: { ...get()[key], [role]: value } } as Partial<SetupState>);

// ---- what a page that is loaded again finds: everything typed, but no pictures
const KEPT = "armlab.setup";
useSetup.subscribe(({ generation, step, mode, name, updateName, ids, cameras }) => {
  if (generation === null) return;
  const drafts = cameras.map((camera) => ({ ...camera, image: "", busy: false }));
  try { sessionStorage.setItem(KEPT, JSON.stringify({ setupId, step, mode, name, updateName, ids, cameras: drafts })); } catch { /* it starts anew then */ }
});
function kept(): Partial<SetupState> {
  try {
    const found = JSON.parse(sessionStorage.getItem(KEPT) ?? "null") as (SetupState & { setupId?: string }) | null;
    if (!found || !setupId || found.setupId !== setupId || !STEPS.includes(found.step) || !Array.isArray(found.cameras)) return {};
    keys = Math.max(keys, ...found.cameras.map(({ key }) => key));
    const { step, mode, name, updateName, ids, cameras } = found;
    return { step, mode, name, updateName, ids, cameras };
  } catch { return {}; }
}
const blank = (index: number): Camera => ({
  key: ++keys, auto: false, name: index ? `camera${index + 1}` : "front", path: "", width: 640, height: 480, fps: 30, fourcc: null, label: "", lerobot: null, image: "", facts: null, error: "", busy: false,
});

/** Another setup of the agent: starts from the device that is set up again, or from what this tab had. */
export async function enterSetup({ generation, setup_cancel: leavable = false, setup_profile: device, setup_id }: Entered) {
  resetSetup();
  setupId = setup_id ?? undefined; // generations count from the start again when the agent does
  const mine = session;
  setSetup({
    rerun: Boolean(device), leavable, ...(device && {
      mode: "update", updateName: device.name, name: device.name, ids: { follower: device.robot?.id ?? "", leader: device.teleop?.id ?? "" }, folder: device.calibration_dir ?? "",
      cameras: Object.entries(device.cameras ?? {}).map(([name, camera], index) => ({ ...blank(index), ...camera, fps: camera.fps ?? 30, path: String(camera.path ?? ""), name, auto: true })),
    }), ...kept(), generation,
  });
  await Promise.all([refreshPorts(), loadCameras(), loadFiles()]);
  if (mine === session && (get().step === "calibration" || get().step === "save")) await arrive(get().step);
}

// ---- steps
async function arrive(step: Step) {
  if (step === "save") await loadDevices();
  await readArms();
}
export async function goTo(step: Step) {
  if (get().exit || get().limp) return; // an arm that is limp is finished or let go first
  setSetup({ step, error: "" });
  if (step === "calibration" || step === "save") await arrive(step);
}
export async function next() {
  const { step } = get();
  if (nextWhy(get())) return;
  if (step === "save") await save(); else await goTo(STEPS[STEPS.indexOf(step) + 1]!);
}

// ---- ports
const ports = ({ ports: list, roles, pending, removed }: Ports) => setSetup({ ports: list, roles, pending, removed });
export async function refreshPorts() {
  const found = await read<Ports>("ports", refreshPorts);
  if (found) ports(found);
}
/** `removed`: the cable is out; `returned`: it is in again. */
export async function identify(role: Role, step: "start" | "removed" | "returned") {
  if (get().portBusy) return;
  const mine = session;
  setSetup({ portBusy: true });
  arm("portError", role, "");
  const found = await send<Ports>("ports/identify", { role, step }, 20_000, (why) => arm("portError", role, why));
  if (mine !== session) return;
  if (found) {
    ports(found);
    if (step === "returned") { arm("checks", role, null); arm("checkError", role, ""); } // it may be another arm now
  }
  setSetup({ portBusy: false });
}
export async function resetPorts() {
  const found = await send<Ports>("ports/reset", undefined, 20_000, (error) => setSetup({ error }));
  if (found) { ports(found); setSetup({ error: "", portError: perArm(""), checks: perArm(null), checkError: perArm("") }); }
}

// ---- cameras
async function loadCameras() {
  const found = await read<{ found: string[]; hint: string | null; max: number }>("cameras", loadCameras);
  if (found) setSetup({ known: found.found, cameraHint: found.hint ?? "", most: found.max });
}
type Found = Pick<Camera, "name" | "path" | "width" | "height" | "fps" | "image"> & Partial<Pick<Camera, "fourcc" | "label" | "lerobot">>;
/** Opens each camera and measures what it gives: nobody has to type a size or a rate. */
export async function findCameras() {
  if (get().finding) return;
  const mine = session;
  setSetup({ finding: true, error: "" });
  const answer = await send<{ found: Found[]; errors?: string[] }>("cameras/find", undefined, 300_000, (error) => setSetup({ error }));
  if (mine !== session) return;
  setSetup({ finding: false });
  if (!answer) return;
  const found = answer.found.map((camera, index): Camera => {
    const { width, height, fps, fourcc = null } = camera;
    return { ...blank(index), ...camera, fourcc, label: camera.label ?? "", lerobot: camera.lerobot ?? { ok: null, error: null }, auto: true, facts: { width, height, fps, fourcc, measured: true } };
  });
  setSetup({ cameras: [...found, ...get().cameras.filter(({ auto }) => !auto)], findErrors: answer.errors ?? [], findDone: true });
}
export function addCamera() {
  const { cameras, most } = get();
  if (cameras.length < most) setSetup({ cameras: [...cameras, blank(cameras.length)] });
}
export const removeCamera = (key: number) => setSetup({ cameras: get().cameras.filter((camera) => camera.key !== key) });
const change = (key: number, what: Partial<Camera>) => setSetup({ cameras: get().cameras.map((camera) => (camera.key === key ? { ...camera, ...what } : camera)) });
/** What was measured belongs to the mode that was asked for: another mode has not been tried. */
export const setCamera = (key: number, what: Partial<Pick<Camera, "name" | "path" | "width" | "height" | "fps">>) =>
  change(key, Object.keys(what).some((field) => field !== "name") ? { ...what, facts: null, image: "", error: "", lerobot: null } : what);
export async function preview(key: number) {
  const camera = get().cameras.find((one) => one.key === key);
  if (!camera || camera.busy || !canPreview(camera)) return;
  const { name, path, width, height, fps } = camera, mine = session;
  const same = () => { const now = get().cameras.find((one) => one.key === key); return now?.path === path && now.width === width && now.height === height && now.fps === fps; };
  change(key, { busy: true, error: "" });
  const seen = await send<{ image: string; width: number; height: number; fps: number | null; requested: { width: number; height: number; fps: number } }>(
    "camera/preview", { name, path: path.trim(), width, height, fps }, 20_000, (error) => { if (same()) change(key, { error, image: "", facts: null }); });
  if (mine !== session) return;
  change(key, { busy: false });
  if (seen && same()) change(key, { image: seen.image, facts: { width: seen.width, height: seen.height, fps: seen.fps, requested: seen.requested } });
}

// ---- calibration
export async function loadFiles() {
  const files = await read<Files>("calibration", loadFiles);
  if (!files) return;
  const { ids } = get();
  setSetup({ files, ids: { follower: ids.follower || files.follower[0] || "follower_arm", leader: ids.leader || files.leader[0] || "leader_arm" } });
  await checkSpan();
}
export async function setId(role: Role, id: string) { arm("ids", role, id); await checkSpan(); }
/** Compares the arms with the files as the step opens: reading moves nothing. */
async function readArms() {
  const mine = session;
  for (const role of ROLES) {
    const { roles, checks, checkError, checking, step, limp } = get();
    if (mine !== session || limp || (step !== "calibration" && step !== "save")) return;
    if (roles[role] && !checks[role] && !checkError[role] && !checking[role]) await checkArm(role);
  }
}
/** Reads the values in the motors. The one file that holds the same is taken: no guess by name or date. */
export async function checkArm(role: Role) {
  if (get().checking[role] || setupLocked()) return;
  const mine = session;
  arm("checking", role, true);
  arm("checkError", role, "");
  const check = await send<Check>("calibration/check", { role }, 120_000, (why) => arm("checkError", role, why));
  if (mine !== session) return;
  arm("checking", role, false);
  arm("checks", role, check);
  if (check?.matches.length === 1) arm("ids", role, check.matches[0]!);
  if (check) await checkSpan();
}
/** The follower goes limp while values are written: the page asks first. */
export async function writeFile(role: Role, { id, path, sha256 }: Pick<CalibFile, "id" | "path" | "sha256">) {
  if (get().writing[role]) return;
  const mine = session;
  arm("writing", role, true);
  arm("checkError", role, "");
  const written = await send<object>(
    "calibration/write",
    { role, id, path, ...(sha256 ? { sha256 } : {}), stops: usePanel.getState().status?.stops ?? 0 },
    60_000,
    (why) => arm("checkError", role, why),
  );
  if (mine !== session) return;
  arm("writing", role, false);
  if (written) await checkArm(role);
}
async function checkSpan() {
  const { follower, leader } = get().ids, [f, l] = [follower.trim(), leader.trim()], mine = session;
  if (!f || !l) return setSetup({ span: [] });
  const answer = await api<{ warnings?: SetupState["span"] }>(`/api/setup/calibration/span?${new URLSearchParams({ follower_id: f, leader_id: l })}`).catch(() => null);
  const { ids } = get();
  if (mine === session && ids.follower.trim() === f && ids.leader.trim() === l) setSetup({ span: answer?.warnings ?? [] });
}
export async function addFolder(path: string): Promise<boolean> {
  setSetup({ folderError: "" });
  const files = await send<Files>("calibration/dirs", { path }, 20_000, (folderError) => setSetup({ folderError }));
  if (files) { setSetup({ files }); await checkSpan(); }
  return files !== null;
}

// ---- save
/** The device that uses these arms already is offered first: its other settings stay as they are. */
async function loadDevices() {
  const answer = await read<{ devices: Device[]; default: string | null }>("devices", loadDevices);
  if (!answer) return;
  const devices = answer.devices.filter(({ valid }) => valid), same = devices.find((device) => device.same_arms);
  setSetup({ devices });
  const { rerun, updateName } = get();
  if (rerun || devices.some(({ name }) => name === updateName)) return; // chosen before
  if (updateName) setSetup({ mode: "new" }); // that one is gone
  const first = same ?? devices.find(({ name }) => name === answer.default) ?? devices[0];
  setSetup({ updateName: first?.name ?? "", ...(same && { mode: "update" }) });
}
export async function save(): Promise<boolean> {
  const state = get();
  if (setupLocked() || state.step !== "save" || nextWhy(state) || busy(state)) return false;
  const mine = session;
  setSetup({ saving: true, error: "" });
  const saved = await send<object>("save", {
    name: savedName(state), update: state.mode === "update", follower_id: state.ids.follower.trim(), leader_id: state.ids.leader.trim(),
    cameras: camerasToSave(state).map(({ name, path, width, height, fps, fourcc }) => ({ name, path: path.trim(), width, height, fps, fourcc })),
    ...(state.folder && { calibration_dir: state.folder }),
  }, 20_000, (error) => setSetup({ error }));
  if (mine !== session) return false;
  setSetup({ saving: false, ...(saved && { exit: "save" }) });
  return saved !== null;
}
const LET_GO_MS = 10_000;
/** The simulated arm makes room. Answers whether it did. */
async function letGo(): Promise<boolean> {
  const gone = () => usePanel.getState().status?.state === "DISCONNECTED";
  if (gone()) return true;
  if (!await command("disconnect", { park: false })) return false;
  return new Promise((resolve) => {
    const end = () => { clearTimeout(timer); stop(); resolve(gone()); };
    const timer = setTimeout(end, LET_GO_MS), stop = usePanel.subscribe(() => { if (gone()) end(); });
    if (gone()) end();
  });
}
export const beginFirstSetup = async (): Promise<string> => (await letGo() ? beginSetup() : text.setup.notLetGo);
/** Asks the agent for setup; the page changes when its mode does. Answers why it was refused. */
export const beginSetup = (): Promise<string> => api("/api/setup/begin", { method: "POST", timeout: 20_000 }).then(() => "", (error: Error) => error.message);
export async function leaveSetup() {
  if (setupLocked() || !get().leavable || busy(get())) return;
  const mine = session;
  setSetup({ exit: "cancel", error: "" });
  await api("/api/setup/cancel", { method: "POST", timeout: 20_000 }).catch((error: Error) => { if (mine === session) setSetup({ exit: "", error: error.message }); });
}
