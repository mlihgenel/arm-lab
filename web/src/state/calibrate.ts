import type { RobotJoint } from "../api/types.gen";
import { create } from "zustand";
import { api, ApiError } from "../api/http";
import { usePanel } from "./panel";
import { checkArm, goTo, loadFiles, save, setId, setSetup, setupLocked, useSetup } from "./setup";
import { calLive, calMain, calView, movedMost, savedName, type Calibrating, type Calibration, type Role } from "./setupRules";

// One arm calibrated by hand, with LeRobot's own steps: the agent does them, this follows.
const nothing: Calibration = { role: null, status: null, busy: false, error: "", held: false, id: "", overwrite: false, moving: null, unsure: false };
export const useCalibration = create<Calibration>(() => nothing);
const get = useCalibration.getState, set = useCalibration.setState;
export const setCalibration = (change: Partial<Pick<Calibration, "held" | "id" | "overwrite">>) => set(change);

const LIVE_MS = 100, RECORDED_MS = 1000, RETRY_MS = 500;
const HAND_MS = 700; // a joint that just stopped stays marked this long
let session = 0, ask = 0, movedAt = 0, timer: ReturnType<typeof setTimeout> | undefined, pendingAttempt: { attempt: string; stops: number } | null = null; // a start without an answer so far
const newAttempt = () => globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
export function resetCalibration() { session++; ask++; pendingAttempt = null; clearTimeout(timer); timer = undefined; set(nothing, true); }

useSetup.subscribe((now, before) => {
  if ((now.saving && !before.saving) || (now.exit && now.exit !== before.exit)) ask++;
});
const setupEnding = () => {
  const { saving, exit } = useSetup.getState();
  return saving || exit !== "" || usePanel.getState().status?.mode !== "setup";
};
const canAdopt = () => !setupEnding() && usePanel.getState().link === "open" && !get().busy && !useSetup.getState().limp;

function follow(ms: number) {
  clearTimeout(timer); // one question at a time: a slow answer never piles others up
  timer = setTimeout(() => void refresh(), ms);
}
/** The agent knows of no calibration: no arm is limp. */
function none() { clearTimeout(timer); set({ status: null, moving: null, unsure: false }); setSetup({ limp: false }); }
async function show(status: Calibrating) {
  const before = get(), now = performance.now(), hand = movedMost(before.status, status);
  if (hand) movedAt = now;
  const kept = status.state === "recording" && now - movedAt < HAND_MS ? before.moving : null;
  set({ status, moving: hand ?? kept, unsure: false });
  setSetup({ limp: calLive(status) });
  if (calLive(status)) follow(status.state === "recorded" ? RECORDED_MS : LIVE_MS); // an emergency stop ends it at any time
  else clearTimeout(timer);
  if (status.state !== "saved" || !status.result || before.status?.state === "saved") return;
  await Promise.all([setId(status.role, status.result.id), loadFiles()]);
  await checkArm(status.role); // the motors hold the new values now
}
async function refresh() {
  if (setupEnding()) return;
  const mine = session, seq = ++ask, attempt = pendingAttempt;
  const path = attempt ? `/api/setup/calibrate/status?${new URLSearchParams({ attempt: attempt.attempt, stops: String(attempt.stops) })}` : "/api/setup/calibrate/status";
  try {
    const status = await api<Calibrating>(path);
    if (mine !== session || seq !== ask || get().busy || setupEnding()) return;
    if (calLive(status)) { pendingAttempt = null; await take(status); }
    else if (attempt) {
      if (status.attempt_done !== true) { follow(RETRY_MS); return; } // the start may still run on the agent
      pendingAttempt = null;
      if (status.role === get().role && status.attempt === attempt.attempt) await show(status);
      else none();
    } else if (status.role === get().role) await show(status);
    else if (get().status || get().unsure) none(); // how another one ended: ours is over, or never began
  } catch { if (mine === session && seq === ask && useSetup.getState().limp && !setupEnding()) follow(RETRY_MS); }
}
async function call(step: "start" | "home" | "finish" | "save" | "cancel", body?: object) {
  if (get().busy || setupLocked()) return;
  const mine = session;
  ask++; // invalidate any in-flight status GET before this POST
  let payload = body;
  set({ busy: true, error: "" });
  clearTimeout(timer);
  // From here on the arm can be limp, whether an answer comes or not: until the agent says how it is.
  if (step === "start") {
    // The agent refuses it after a stop that came later than this press.
    pendingAttempt = { attempt: newAttempt(), stops: usePanel.getState().status?.stops ?? 0 };
    payload = { ...body, ...pendingAttempt };
    setSetup({ limp: true });
  } else if (step !== "cancel" && get().status?.attempt) payload = { ...body, attempt: get().status!.attempt }; // late, it must not reach the next one
  try {
    const status = await api<Calibrating>(`/api/setup/calibrate/${step}`, { method: "POST", body: payload, timeout: 60_000 });
    if (mine !== session) return;
    if (step === "start" || (step === "cancel" && status.attempt_done !== false)) pendingAttempt = null;
    set({ busy: false });
    await show(status);
  } catch (error) {
    if (mine !== session) return;
    // An explicit 4xx refusal (other than timeout) means the agent received and rejected this start.
    if (step === "start" && error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408) pendingAttempt = null;
    set({ busy: false, error: (error as Error).message, unsure: get().status === null || pendingAttempt !== null });
    await refresh();
  }
}

export function openCalibration(role: Role) {
  if (useSetup.getState().limp) return;
  resetCalibration();
  set({ role, id: `${savedName(useSetup.getState()) || "so101"}_${role}` });
}
/** One arm of a device that is set up already: straight to its first step. A port that was not found
 *  is looked for first, and a page that was loaded again stays where it was. */
export async function calibrateOnly(role: Role) {
  const { step, roles, generation } = useSetup.getState();
  if (step !== "ports" || !roles[role]) return;
  await goTo("calibration");
  const now = useSetup.getState();
  if (now.generation === generation && now.step === "calibration" && !get().role) openCalibration(role);
}
/** After it: the device keeps the new file. What is missing is said on the page that saves. */
export async function saveCalibrated() {
  await closeCalibration();
  await goTo("save");
  await save();
}
/** An arm that is limp without this page knowing: it was loaded again, or another tab began. */
export async function adoptCalibration() {
  if (!canAdopt()) return; // it is followed already, or the setup is over
  const mine = session, seq = ++ask;
  const status = await api<Calibrating>("/api/setup/calibrate/status").catch(() => null);
  if (mine === session && seq === ask && canAdopt() && calLive(status)) await take(status!);
}
/** An arm is limp, maybe not the one that this page had open: another tab can have begun. */
async function take(status: Calibrating) {
  if (status.role !== get().role) {
    resetCalibration(); setSetup({ limp: false });
    openCalibration(status.role);
  }
  setSetup({ step: "calibration" });
  await show(status);
}
/** The main button: what it does depends on how far the arm is. */
export async function calibrateNext(joints: RobotJoint[]) {
  const { role, busy, id, overwrite } = get();
  if (!role || busy) return;
  const { view, why } = calMain(get(), useSetup.getState().files, joints);
  if (why) return;
  if (view === "prepare") await call("start", { role });
  else if (view === "middle") await call("home");
  else if (view === "range") await call("finish");
  else if (view === "save") await call("save", { id: id.trim(), overwrite });
  else if (view === "saved") await closeCalibration();
  else openCalibration(role); // from the first step
}
export async function cancelCalibration() {
  if (useSetup.getState().limp) await call("cancel", pendingAttempt ? { attempt: pendingAttempt.attempt } : undefined);
  if (!get().status?.homed) await closeCalibration(); // before the middle pose nothing changed in the motors
}
export async function closeCalibration() {
  const { role, status, busy } = get();
  if (!role || busy || useSetup.getState().limp) return;
  const stopped = calView(status) === "stopped" && status!.homed;
  resetCalibration();
  if (stopped) await checkArm(role); // what the motors hold now
}
