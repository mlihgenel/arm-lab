import { command, useRefusal } from "../../state/arm";
import { useStatus } from "../../state/panel";
import { text } from "../../text/en";
import { Button, Panel, Segmented } from "../../ui";
import css from "./Operate.module.css";

const words = text.sim;
const options = (labels: Record<string, string>) => Object.entries(labels).map(([value, label]) => ({ value, label }));

export function SceneControls() {
  const scene = useStatus((status) => status.sim_scene, null) ?? "cube";
  const turn = useStatus((status) => status.sim_gripper_turn, null) ?? 0;
  const noScene = useRefusal("sim_scene");
  const noReset = useRefusal("sim_reset");
  const noTurn = useRefusal("sim_gripper");
  return (
    <Panel title={words.title} tone="glass" collapsible>
      <div className={css.choice}><span>{words.scene}</span>
        <Segmented label={words.scene} value={scene} options={options(words.scenes)} disabled={Boolean(noScene)} title={noScene ?? undefined}
          onChange={(next) => { if (next !== scene) void command("sim_scene", { scene: next }); }} /></div>
      <div className={css.buttons}>
        <Button size="s" tucked why={noReset ?? undefined} onClick={() => void command("sim_reset")}>{words.reset}</Button>
        <Button size="s" tucked why={noTurn ?? undefined} onClick={() => void command("sim_gripper", { turn: (turn + 270) % 360 })}>{words.turn}</Button>
      </div>
      <p className={css.note}>{noScene === text.why.states.DISCONNECTED ? "" : noReset ? words.sceneNote : words.note}</p>
    </Panel>
  );
}
