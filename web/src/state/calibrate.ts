import type { RobotJoint } from "../api/types.gen";
import { create } from "zustand";
import { api } from "../api/http";
import { checkArm, loadFiles, setId, setSetup, setupLocked, useSetup } from "./setup";
import { calLive, calMain, calView, movedMost, savedName, type Calibrating, type Calibration, type Role } from "./setupRules";

// One arm calibrated by hand, with LeRobot's own steps: the agent does them, this follows.
const nothing: Calibration = { role: null, status: null, busy: false, error: "", held: false, id: "", overwrite: false, moving: null };
export const useCalibration = create<Calibration>(() => nothing);
const get = useCalibration.getState, set = useCalibration.setState;
export const setCalibration = (change: Partial<Pick<Calibration, "held" | "id" | "overwrite">>) => set(change);

const LIVE_MS = 100, RECORDED_MS = 1000, RETRY_MS = 500;
const HAND_MS = 700; // a joint that just stopped stays marked this long
let session = 0, movedAt = 0, timer: ReturnType<typeof setTimeout> | undefined;
export function resetCalibration() { session++; clearTimeout(timer); timer = undefined; set(nothing, true); }

function follow(ms: number) {
  clearTimeout(timer); // one question at a time: a slow answer never piles others up
  timer = setTimeout(() => void refresh(), ms);
}
async function show(status: Calibrating) {
  const before = get(), now = performance.now(), hand = movedMost(before.status, status);
  if (hand) movedAt = now;
  const kept = status.state === "recording" && now - movedAt < HAND_MS ? before.moving : null;
  set({ status, moving: hand ?? kept });
  setSetup({ limp: calLive(status) });
  if (calLive(status)) follow(status.state === "recorded" ? RECORDED_MS : LIVE_MS); // an emergency stop ends it at any time
  else clearTimeout(timer);
  if (status.state !== "saved" || !status.result || before.status?.state === "saved") return;
  await Promise.all([setId(status.role, status.result.id), loadFiles()]);
  await checkArm(status.role); // the motors hold the new values now
}
async function refresh() {
  const mine = session;
  try {
    const status = await api<Calibrating>("/api/setup/calibrate/status");
    if (mine !== session || get().busy || (status.role && status.role !== get().role)) return;
    if (status.state !== "idle") await show(status);
    else if (get().status) { set({ status: null, moving: null }); setSetup({ limp: false }); } // the agent knows of none any more
  } catch { if (mine === session && useSetup.getState().limp) follow(RETRY_MS); }
}
async function call(step: "start" | "home" | "finish" | "save" | "cancel", body?: object) {
  if (get().busy || setupLocked()) return;
  const mine = session;
  set({ busy: true, error: "" });
  clearTimeout(timer);
  try {
    const status = await api<Calibrating>(`/api/setup/calibrate/${step}`, { method: "POST", body, timeout: 60_000 });
    if (mine !== session) return;
    set({ busy: false });
    await show(status);
  } catch (error) {
    if (mine !== session) return;
    set({ busy: false, error: (error as Error).message });
    await refresh();
  }
}

export function openCalibration(role: Role) {
  if (useSetup.getState().limp) return;
  resetCalibration();
  set({ role, id: `${savedName(useSetup.getState()) || "so101"}_${role}` });
}
/** A page that is loaded again finds the arm still limp: it goes on from there. */
export async function adoptCalibration() {
  const mine = session, status = await api<Calibrating>("/api/setup/calibrate/status").catch(() => null);
  if (mine !== session || !calLive(status) || get().role) return;
  openCalibration(status!.role);
  setSetup({ step: "calibration" });
  await show(status!);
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
  if (calLive(get().status)) await call("cancel");
  if (!get().status?.homed) await closeCalibration(); // before the middle pose nothing changed in the motors
}
export async function closeCalibration() {
  const { role, status, busy } = get();
  if (!role || busy || calLive(status)) return;
  const stopped = calView(status) === "stopped" && status!.homed;
  resetCalibration();
  if (stopped) await checkArm(role); // what the motors hold now
}
