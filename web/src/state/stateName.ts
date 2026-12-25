import type { PanelStatus } from "../api/types.gen";
import { text } from "../text/en";

/** What the arm does, in words. */
export const stateName = ({ state, job }: Pick<PanelStatus, "state" | "job">) =>
  state === "PARKING" && job.phase === "by_hand" ? text.states.MOVING! : text.states[state] ?? state;
