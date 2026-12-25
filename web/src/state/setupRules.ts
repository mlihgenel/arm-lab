import type { PanelStatus, RobotJoint } from "../api/types.gen";
import { text } from "../text/en";

// What the setup shows, worked out from what is known. Nothing here asks or changes anything.
const words = text.setup;
export const STEPS = ["ports", "cameras", "calibration", "save"] as const;
export type Step = (typeof STEPS)[number];
export const ROLES = ["follower", "leader"] as const;
export type Role = (typeof ROLES)[number];
export type Tone = "ok" | "warn" | "stop" | "off";
type PerArm<T> = Record<Role, T>;

export interface Port { device: string; serial: string | null; description: string }
export interface Ports { ports: Port[]; roles: Partial<PerArm<Port>>; pending: Role | null; removed: Partial<PerArm<Port>> }
interface Facts { width: number; height: number; fps: number | null; fourcc?: string | null; measured?: boolean; requested?: { width: number; height: number; fps: number } }
/** `auto`: found by the agent, which measured its size and rate; otherwise typed by hand. */
export interface Camera {
  key: number; auto: boolean; name: string; path: string; width: number; height: number; fps: number; fourcc: string | null;
  label: string; lerobot: { ok: boolean | null; error: string | null } | null; image: string; facts: Facts | null; error: string; busy: boolean;
}
export interface CalibFile { id: string; path: string; sha256?: string | null; match: boolean; error: string | null; differs: number; source?: string; legacy?: boolean; in_place?: boolean }
export interface Check { files: CalibFile[]; matches: string[] }
export interface Files { dir: string; extra: string[]; follower: string[]; leader: string[]; follower_in_use?: string[]; leader_in_use?: string[] }
export interface Device { name: string; valid: boolean; same_arms: boolean; ids?: string[]; cameras?: string[] }
export interface SetupState extends Ports {
  generation: number | null; step: Step; rerun: boolean; leavable: boolean; exit: "" | "save" | "cancel"; error: string; limp: boolean; finding: boolean; findDone: boolean; findErrors: string[];
  portError: PerArm<string>; portBusy: boolean; cameras: Camera[]; known: string[]; most: number; cameraHint: string;
  files: Files; ids: PerArm<string>; checks: PerArm<Check | null>; checking: PerArm<boolean>; checkError: PerArm<string>; writing: PerArm<boolean>; folderError: string;
  span: { joint: string; narrower: Role; message: string }[];
  devices: Device[]; mode: "new" | "update"; name: string; updateName: string; folder: string; saving: boolean;
}

export const portCard = ({ pending, removed, roles }: Ports, role: Role) => {
  const looking = pending === role, state = looking ? (removed[role] ? "back" : "pull") : roles[role] ? "found" : "missing";
  return { state, chip: words.portChips[state]!, main: looking || (!pending && role === ROLES.find((one) => !roles[one])),
    say: state === "back" ? words.plugBack(role) : state === "pull" ? words.pullCable(role) : "" };
};
export const portLabel = (port: Port | undefined) => (port ? port.device + (port.serial ? ` · ${port.serial}` : "") : "–");

const said = (path: string) => path.trim() !== "";
export function cameraChip({ lerobot, error, facts, auto }: Camera): { text: string; tone: Tone } {
  if (lerobot?.ok === false || error) return { text: words.cameraBad, tone: "stop" };
  if (lerobot?.ok || facts) return { text: words.cameraWorks, tone: "ok" };
  return { text: auto ? words.cameraSaved : words.cameraUntried, tone: "off" };
}
export function cameraFacts({ facts, auto, width, height, fps }: Camera): string {
  if (!facts) return auto ? words.savedFacts(width, height, fps) : "";
  return facts.measured ? words.measuredFacts(facts.width, facts.height, facts.fps) + (facts.fourcc ? ` · ${facts.fourcc}` : "") : words.cameraFacts(facts.width, facts.height, facts.fps);
}
export function lerobotSaid({ lerobot, auto }: Camera): string {
  if (!auto || !lerobot) return "";
  return lerobot.ok === true ? words.lerobotOk : lerobot.ok === false ? words.lerobotFailed(lerobot.error ?? "") : lerobot.error || words.lerobotUnchecked;
}
/** A mode typed by hand that the camera did not deliver: a recording would say something wrong. */
export function mismatch({ facts }: Camera): string {
  const asked = facts?.requested;
  if (!facts || facts.measured || !asked) return "";
  const slow = facts.fps !== null && facts.fps < 0.8 * asked.fps;
  return facts.width !== asked.width || facts.height !== asked.height || slow ? words.mismatch(asked.width, asked.height, asked.fps, facts.width, facts.height, facts.fps) : "";
}
export const camerasToSave = ({ cameras }: SetupState) => cameras.filter(({ path }) => said(path));
const real = ({ width, height, fps }: Camera) => width > 0 && height > 0 && fps > 0; // 0: what was typed is no number
export const canPreview = (camera: Camera) => said(camera.path) && real(camera);
const refusedCamera = (state: SetupState) => camerasToSave(state).some(({ lerobot }) => lerobot?.ok === false);
export const sizesDiffer = (state: SetupState) => new Set(camerasToSave(state).map(({ width, height }) => `${width}×${height}`)).size > 1;

/** The arm that must be calibrated before the first Connect. */
export const needsCalibration = ({ checks }: SetupState) => ROLES.find((role) => checks[role]?.matches.length === 0) ?? null;
export function armCard(state: SetupState, role: Role) {
  const id = state.ids[role].trim(), check = state.checks[role];
  const as = (kind: string, said: string, tone: Tone = "off") => ({ kind, said, tone, chip: words.armChips[kind]!, main: kind === "needs" && needsCalibration(state) === role });
  if (!state.roles[role]) return as("unplugged", words.needArms([role]));
  if (state.checking[role]) return as("reading", words.readingText);
  if (state.checkError[role]) return as("error", state.checkError[role], "stop");
  if (!check) return as("unread", state.files[role].includes(id) ? words.calibFound : words.calibMissing);
  if (!check.matches.length) return as("needs", words.calibNoMatch, "warn");
  return check.matches.includes(id) ? as("ready", words.calibMatch(id), "ok") : as("choose", words.calibNotThis(id), "warn");
}
export function fileSaid({ match, error, differs, legacy, source, in_place }: CalibFile): string {
  return [match ? words.fileMatches : error || words.fileDiffers(differs), legacy && words.whereLegacy, source && source !== "lerobot" && (source === "added" ? words.whereAdded : source), match && !in_place && words.willCopy].filter(Boolean).join(" · ");
}

export const busy = (state: SetupState) => state.saving || state.finding || state.portBusy || state.cameras.some((camera) => camera.busy)
  || ROLES.some((role) => state.checking[role] || state.writing[role]);
export const savedName = ({ mode, updateName, name }: SetupState) => (mode === "update" ? updateName : name).trim();
/** Why Next, or Save, is closed; "" when it is open. */
export function nextWhy(state: SetupState): string {
  const missing = ROLES.filter((role) => !state.roles[role]);
  if ((state.step === "ports" || state.step === "save") && missing.length) return words.needArms(missing);
  if (state.step !== "save") return "";
  if (state.saving) return words.saving;
  if (!savedName(state)) return words.needName;
  const nameless = ROLES.find((role) => !state.ids[role].trim());
  if (nameless) return words.needId(nameless);
  const odd = camerasToSave(state).find((camera) => !real(camera));
  if (odd) return words.badMode(odd.name);
  return refusedCamera(state) ? words.cameraRefused : busy(state) ? words.stillBusy : "";
}
/** Why setup cannot begin now; "" when it can. `first`: a simulated arm runs, and is let go for it. */
export function beginWhy(open: boolean, status: PanelStatus | null, first = false): string {
  if (!open || !status || status.worker_stale) return words.needConnection;
  if (!status.operator) return words.needControl;
  if (status.transitioning) return words.waitTransition;
  if (first) return ["DISCONNECTED", "IDLE", "ERROR"].includes(status.state) ? "" : words.stopFirst;
  if (status.sim) return words.simFirst;
  if (status.state !== "DISCONNECTED") return words.disconnectFirst;
  return status.job.dataset ? words.finishRecording : "";
}
/** What to know before going on, although nothing keeps Next closed. */
export function nextNote(state: SetupState): string {
  if (state.step === "cameras") return words.cameraCount(state.cameras.length);
  const role = state.step === "calibration" || state.step === "save" ? needsCalibration(state) : null;
  return role ? words.calibrateFirst(role) : "";
}

export interface Calibrating {
  role: Role; state: "ready" | "recording" | "recorded" | "saved" | "cancelled" | "error" | "idle"; message: string; homed: boolean; full_turn: string[];
  joints: Record<string, { raw: number; deg: number; min?: number; max?: number; min_deg?: number; max_deg?: number }>; result: { id: string; path: string; backup: string } | null;
  attempt?: string; attempt_done?: boolean;
}
export type CalView = "prepare" | "middle" | "range" | "save" | "saved" | "stopped";
/** The arm is limp and its port is held. */
export const calLive = (status: Calibrating | null) => status !== null && ["ready", "recording", "recorded"].includes(status.state);
export const calView = (status: Calibrating | null): CalView => (!status ? "prepare" : ({ ready: "middle", recording: "range", recorded: "save", saved: "saved" } as Record<string, CalView>)[status.state] ?? "stopped");
const LEAST_RANGE = 100; // calibsession.MIN_RANGE: a smaller sweep is suspicious
export function calRows(status: Calibrating, joints: RobotJoint[], moving: string | null) {
  return joints.filter(({ name }) => name in status.joints).map(({ name, title }) => {
    const { min = 0, max = 0, min_deg: low, max_deg: high, deg } = status.joints[name]!;
    const span = max - min, full = status.full_turn.includes(name), hand = status.state === "recording" && moving === name;
    const state = full ? "skip" : span <= 0 ? "still" : span < LEAST_RANGE ? "small" : "ok";
    return { name, title, state, moving: hand, said: hand && !full && state !== "ok" ? words.calMovingNow : words.calStates[state]!,
      range: span > 0 && !full && low !== undefined && high !== undefined ? words.calRange(low, high) : "–", low: low ?? 0, high: high ?? 0, at: deg };
  });
}
export function calProgress(rows: ReturnType<typeof calRows>) {
  const count = rows.filter(({ state }) => state !== "skip"), titles = (state: string) => count.filter((row) => row.state === state).map(({ title }) => title);
  const [still, small] = [titles("still"), titles("small")];
  return { done: titles("ok").length, total: count.length, why: still.length ? words.calStill(still) : "", note: !still.length && small.length ? words.calSmall(small) : "" };
}
export interface Calibration { role: Role | null; status: Calibrating | null; busy: boolean; error: string; held: boolean; id: string; overwrite: boolean; moving: string | null; unsure: boolean }
/** The one main button of the calibration, and why it is closed. */
export function calMain({ role, status, held, id, overwrite, unsure }: Calibration, files: Files, joints: RobotJoint[]): { view: CalView; label: string; why: string; note: string } {
  const view = calView(status), range = view === "range" && status ? calProgress(calRows(status, joints, null)) : null, name = id.trim();
  const why = unsure ? words.calUnsure : view === "prepare" && !held ? words.calHoldFirst : range ? range.why : view !== "save" ? "" : !name ? words.calNeedName : role && files[role].includes(name) && !overwrite ? words.calNameTaken : "";
  return { view, label: words.calMain[view] ?? words.calAgain, why, note: range?.note ?? "" };
}
const LEAST_MOVE = 8; // motor steps between two answers that are more than noise
/** The joint in the person's hand: the one that moved most between two answers. */
export function movedMost(before: Calibrating | null, now: Calibrating): string | null {
  let [most, found]: [number, string | null] = [LEAST_MOVE, null];
  if (before?.state !== "recording" || now.state !== "recording") return null;
  for (const [name, { raw }] of Object.entries(now.joints)) {
    const by = Math.abs(raw - (before.joints[name]?.raw ?? raw));
    if (by >= most) [most, found] = [by, name];
  }
  return found;
}
/** What the 3D arm shows: the pose to copy, then the arm as it is. */
export function calPose(status: Calibrating | null, joints: RobotJoint[]): Record<string, number> {
  return Object.fromEntries(joints.map(({ name, unit }) => {
    const now = status?.homed ? status.joints[name] : undefined, middle = unit === "percent" ? 50 : 0;
    if (!now) return [name, middle];
    const span = (now.max ?? 0) - (now.min ?? 0);
    return [name, unit !== "percent" ? now.deg : span > 0 ? ((now.raw - now.min!) / span) * 100 : middle];
  }));
}

/** What will be saved, one row each, and the step that changes it. */
export function summary(state: SetupState) {
  const arms = ROLES.map((role) => {
    const { kind, chip, tone } = armCard(state, role), port = state.roles[role];
    return { key: role, step: (port ? "calibration" : "ports") as Step, image: "", title: words[role], detail: portLabel(port), extra: state.ids[role], chip: kind === "ready" ? words.calibrated : chip, tone };
  });
  const cameras = camerasToSave(state).map((camera) => {
    const { text: chip, tone } = cameraChip(camera), { key, image, name, label, path, width, height, fps } = camera;
    return { key: `camera${key}`, step: "cameras" as Step, image, title: words.cameraNamed(name), detail: label ? `${label} · ${path}` : path, extra: words.savedFacts(width, height, fps), chip, tone };
  });
  return [...arms, ...cameras];
}
