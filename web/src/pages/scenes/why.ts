import { refusal } from "../../state/arm";
import { usePanel } from "../../state/panel";
import { text } from "../../text/en";

/** Why this scene cannot be simulated next. */
export function useNoChoice() {
  return usePanel((panel) => (panel.link !== "open" ? text.why.link : panel.status && !panel.status.sim ? text.scenes.realArm
    : panel.status?.operator && !["", "DISCONNECTED"].includes(panel.status.state) ? text.sim.sceneNote : refusal("sim_scene", panel)));
}
/** Why nothing can be stored, checked or thrown away. */
export const useNoControl = () => usePanel(({ link, status }) => (link !== "open" ? text.why.link : status?.operator ? null : text.why.control));
