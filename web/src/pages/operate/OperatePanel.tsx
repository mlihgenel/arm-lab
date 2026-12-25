import { useStatus } from "../../state/panel";
import { JointsPanel } from "./JointsPanel";
import { PicturePanel } from "./PicturePanel";
import { ReadyPanel } from "./ReadyPanel";
import { SceneControls } from "./SceneControls";

export function OperatePanel() {
  const sim = useStatus((status) => status.sim, false);
  return <><JointsPanel /><ReadyPanel />{sim && <SceneControls />}<PicturePanel /></>;
}
