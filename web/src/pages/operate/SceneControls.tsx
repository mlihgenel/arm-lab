import { chooseScene, command, putSceneBack, sceneRefusal, useRefusal } from "../../state/arm";
import { usePanel, useStatus } from "../../state/panel";
import { sceneTitle, useScenes } from "../../state/scenes";
import { text } from "../../text/en";
import { Button, Field, Panel, Segmented } from "../../ui";
import css from "./Operate.module.css";

const words = text.sim;
const options = (labels: Record<string, string>) => Object.entries(labels).map(([value, label]) => ({ value, label }));

export function SceneControls() {
  const scene = useStatus((status) => status.sim_scene, null) ?? "cube";
  const trying = useStatus((status) => status.sim_scene_trying, false);
  const undo = useStatus((status) => status.sim_scene_undo, null);
  const turn = useStatus((status) => status.sim_gripper_turn, null) ?? 0;
  const noScene = usePanel(sceneRefusal);
  const noReset = useRefusal("sim_reset");
  const noTurn = useRefusal("sim_gripper");
  const connected = useStatus((status) => status.state !== "DISCONNECTED", false);
  const rows = useScenes();
  const running = useStatus((status) => status.sim_scene_revision, null);
  const row = rows.find(({ name }) => name === scene);
  const newer = !trying && connected && running && row?.revision && row.revision !== running ? row : null;
  const listed = rows.some(({ name }) => name === scene) ? rows : [...rows, { name: scene, problem: null }];
  const choose = (next: string) => { if (next !== scene) void chooseScene(next); };
  return (
    <Panel title={words.title} tone="glass" collapsible>
      {trying && <p role="status" className={css.note}>{words.trying}</p>}
      {undo && <Button size="s" tucked why={noScene ?? undefined} onClick={() => void putSceneBack(undo)}>{words.putBack}</Button>}
      {newer && <><p role="status" className={css.note}>{words.newer(newer.made_by)}</p>
        <Button size="s" variant="primary" tucked why={noScene ?? undefined} onClick={() => void chooseScene(scene)}>{words.takeNewer}</Button></>}
      {!(scene in words.scenes) || rows.some(({ builtin }) => !builtin) ? <>
        <Field label={words.scene}>
          <select value={scene} disabled={Boolean(noScene)} title={noScene ?? undefined} onChange={({ target }) => choose(target.value)}>
            {listed.map(({ name, problem }) => <option key={name} value={name} disabled={Boolean(problem)}>{sceneTitle(name, rows)}</option>)}
          </select></Field>
        {rows.map(({ name, problem }) => problem && <p key={name} className={css.note}>{words.broken(name, problem)}</p>)}
      </> : <div className={css.choice}><span>{words.scene}</span>
        <Segmented label={words.scene} value={scene} options={options(words.scenes)} disabled={Boolean(noScene)} title={noScene ?? undefined}
          onChange={choose} /></div>}
      <div className={css.buttons}>
        <Button size="s" tucked why={noReset ?? undefined} onClick={() => void command("sim_reset")}>{words.reset}</Button>
        {connected && <Button size="s" tucked why={noScene ?? undefined} onClick={() => void chooseScene(scene)}>{words.restart}</Button>}
        <Button size="s" tucked why={noTurn ?? undefined} onClick={() => void command("sim_gripper", { turn: (turn + 270) % 360 })}>{words.turn}</Button>
      </div>
      <p className={css.note}>{noReset ? "" : `${words.note} ${words.sceneNote}`}</p>
    </Panel>
  );
}
