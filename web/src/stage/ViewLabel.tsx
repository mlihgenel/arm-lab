import { command, useRefusal } from "../state/arm";
import { useStatus } from "../state/panel";
import { text } from "../text/en";
import { Button } from "../ui";
import css from "./Stage.module.css";
import { cameraOf, type ViewId } from "./useStageView";

export const viewName = (view: ViewId) => cameraOf(view) ?? text.views.arm;

/** Name and state of a view. */
export function ViewLabel({ view }: { view: ViewId }) {
  const name = cameraOf(view) ?? "";
  const facts = useStatus((status) => {
    const camera = status.cameras[name];
    if (!camera) return "";
    if (camera.primary && status.sim && status.camera.preview_view === "table") return text.camera.table;
    return camera.primary && !camera.problem && status.camera.fps !== null && status.camera.fps !== undefined ? text.camera.fps(status.camera.fps) : "";
  }, "");
  const recording = useStatus((status) => name in status.cameras && status.job.phase === "recording", false);
  const silent = useStatus((status) => Boolean(status.cameras[name]?.primary && status.camera.problem), false);
  const refused = useRefusal("camera_reconnect");
  return (
    <div className={css.label}>
      <span className={css.name}>{viewName(view)}</span>
      {facts && <span className={css.facts}>{facts}</span>}
      {recording && <span className={css.rec}>{text.camera.recording}</span>}
      {silent && !refused && <Button size="s" aria-label={text.camera.reopenNamed(name)}
        onClick={() => void command("camera_reconnect")}>{text.camera.reopen}</Button>}
    </div>
  );
}
