import type { Draft3d, Hands } from "../stage/three/editing";

// The canvas is not there in these tests; what it is told and what it tells is.
export const view = { hands: null as Hands | null, drawn: null as Draft3d | null };
const renderer = {
  attach() {}, detach() {}, setSafeArea() {}, setView() {}, setLive() {}, setTable() {}, setTries() {}, turnGripper() {}, setJoints() {}, key: () => false,
  push: (key: string) => ({ ArrowUp: [1, 0], ArrowRight: [0, -1] })[key] ?? null,
  edit(hands: Hands | null) { view.hands = hands; }, showDraft(draft: Draft3d) { view.drawn = draft; },
};
/** For `vi.mock("../../stage/loadRenderer", ...)`. */
export const stage = { loadRenderer: async () => renderer };
