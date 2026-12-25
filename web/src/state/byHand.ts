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
const holds = new Map<string, Set<string>>(); // the fingers and keys on each slider
const dropped = new Set<string>(); // sliders that were held at a stop: what they do counts again after a new press

/** The arm can be moved this way now: it is a simulated one, and nothing else moves it. */
export const movableNow = ({ state, job, movable }: PanelStatus) =>
  Object.keys(movable ?? {}).length > 0 && (state === "IDLE" || (state === "PARKING" && job.phase === "by_hand"));

/** `alone`: nothing else can be on this slider any more, whatever was heard of it. */
export function grab(name: string, by: string, alone = false) {
  if (alone) release(name);
  holds.set(name, (holds.get(name) ?? new Set()).add(by));
}
/** Without `by`: whatever holds it. */
export function release(name: string, by?: string) {
  const left = holds.get(name);
  if (by !== undefined && left) { left.delete(by); if (left.size) return; }
  holds.delete(name);
  dropped.delete(name);
}
/** Someone stopped the arm, or something else moves it. A drag that is still going on moves nothing more. */
export function drop() {
  session++;
  waiting = {};
  for (const name of holds.keys()) dropped.add(name);
  if (Object.keys(useByHand.getState().goals).length) set({ goals: {} });
}
export function resetByHand() { drop(); holds.clear(); dropped.clear(); sending = false; }

const open = ({ link, estop, status }: ReturnType<typeof usePanel.getState>) =>
  link === "open" && estop !== "sending" && status !== null && status.operator && !status.worker_stale && movableNow(status);

export function moveJoint(name: string, value: number) {
  if (dropped.has(name) || !open(usePanel.getState())) return;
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
  if (!open(now) || now.status!.stops !== before.status?.stops || now.status!.generation !== before.status.generation) drop();
});
