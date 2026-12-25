import { useStatus } from "../../state/panel";
import { recordingNow } from "../../state/recording";
import { SceneControls } from "../operate/SceneControls";
import { Result } from "./Result";
import { SetupPanel } from "./SetupPanel";
import { TakePanel } from "./TakePanel";

export function RecordPanel() {
  const recording = useStatus(recordingNow, false);
  const sim = useStatus((status) => status.sim, false);
  return recording ? <TakePanel /> : <><Result /><SetupPanel />{sim && <SceneControls />}</>;
}
