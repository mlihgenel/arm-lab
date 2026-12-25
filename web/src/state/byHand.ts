import { create } from "zustand";
import { send } from "../api/commands";
import type { PanelStatus } from "../api/types.gen";
import { notify, usePanel } from "./panel";

// The simulated arm moved joint by joint with the sliders of the Joints panel (`sim_joints`).

const EVERY_MS = 50; // the arm needs no more places than this while a slider is dragged

/** Where this tab sent the joints. Kept while they stay there: the gripper on a cube is not where it was sent. */
export const useByHand = create<{ goals: Record<string, number> }>(() => ({ goals: {} }));
const set = useByHand.setState;

let waiting: Record<string, number> = {}; // not sent yet
let sending = false, session = 0;
let held = false, dropped = false; // a slider is under a finger, or a key is down; what it does counts no more

/** The arm can be moved this way now: it is a simulated one, and nothing else moves it. */
export const movableNow = ({ state, job, movable }: PanelStatus) =>
  Object.keys(movable ?? {}).length > 0 && (state === "IDLE" || (state === "PARKING" && job.phase === "by_hand"));

export function grab() { held = true; dropped = false; }
export function release() { held = false; dropped = false; }
/** Someone stopped the arm, or something else moves it. A drag that is still going on moves nothing more. */
export function drop() {
  session++;
  waiting = {};
  dropped = held;
  if (Object.keys(useByHand.getState().goals).length) set({ goals: {} });
}
export function resetByHand() { drop(); release(); sending = false; }

export function moveJoint(name: string, value: number) {
  if (dropped) return;
  waiting[name] = value;
  set({ goals: { ...useByHand.getState().goals, [name]: value } });
  void next();
}
async function next() {
  if (sending || !Object.keys(waiting).length) return;
  const joints = waiting, mine = session;
  waiting = {};
  sending = true;
  try {
    // The agent refuses it after a stop that this tab did not know of.
    await send("sim_joints", { joints, stops: usePanel.getState().status?.stops ?? 0 });
    await new Promise((resolve) => setTimeout(resolve, EVERY_MS));
  } catch (error) {
    if (mine === session) { drop(); notify({ text: (error as Error).message, source: "sim_joints" }); }
  }
  sending = false;
  void next();
}

usePanel.subscribe((now, before) => {
  if (now.status === before.status && now.link === before.link && now.estop === before.estop) return;
  const { status } = now;
  if (now.link !== "open" || now.estop === "sending" || !status || !status.operator || status.worker_stale || !movableNow(status)
    || status.stops !== before.status?.stops || status.generation !== before.status.generation) drop();
});
