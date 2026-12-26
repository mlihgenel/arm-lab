import { Volume2, VolumeX } from "lucide-react";
import { useEffect } from "react";
import type { PanelStatus } from "../../api/types.gen";
import { connected, leaderAway } from "../../state/arm";
import { useConfig, type Config } from "../../state/config";
import { usePanel, useStatus } from "../../state/panel";
import { addTo, appendable, diskNeed, formProblems, LIMITS, loadDatasets, setForm, startNew, TASK_LENGTH, useForm, useRecording } from "../../state/recording";
import { useRobot } from "../../state/robot";
import { go } from "../../routes";
import { useCheckedScene, useSceneFailure, useScenes } from "../../state/scenes";
import { setSound, useSound } from "../../state/sounds";
import { text } from "../../text/en";
import { Button, CheckList, Field, NumberField, Panel, Segmented, type CheckItem } from "../../ui";
import { readiness, withReopen } from "../operate/ReadyPanel";
import { SaveRestButton } from "../operate/SaveRest";
import css from "./Record.module.css";

const words = text.record;

export function SoundSwitch() {
  const on = useSound((sound) => sound.on);
  return <Button size="s" variant="quiet" icon={on ? Volume2 : VolumeX} aria-label={words.sound} aria-pressed={on} title={words.sound} onClick={() => setSound(!on)} />;
}

function diskCheck(status: PanelStatus, config: Config | null, seconds: number | null): CheckItem[] {
  const free = status.host?.disk_free_gb;
  const need = diskNeed(config, seconds);
  return typeof free === "number" && need !== null && free < need
    ? [{ key: "disk", ok: false, label: words.disk, hint: words.diskShort(free, need) }] : [];
}

const sceneCheck = (failure: ReturnType<typeof useSceneFailure>): CheckItem[] => (failure
  ? [{ key: "scene", ok: false, label: text.scenes.gate, hint: failure.why, fix: { label: text.scenes.gateOpen, run: () => go(`scenes/${failure.name}`) } }] : []);

/** Elsewhere a simulated arm does without its leader. */
const leaderCheck = (status: PanelStatus): CheckItem[] => (status.leader_missing || (leaderAway(status) && !connected(status.state))
  ? [{ key: "leader", ok: false, label: words.leader, hint: words.leaderNeeded }] : []);

function Checks() {
  const status = usePanel((panel) => panel.status);
  const config = useConfig();
  const robot = useRobot();
  const seconds = useForm((form) => form.episode_s);
  const failure = useSceneFailure();
  useCheckedScene();
  if (!status) return null;
  const wrong = [...leaderCheck(status), ...withReopen(readiness(status, config, robot), status), ...diskCheck(status, config, seconds), ...sceneCheck(failure)].filter(({ ok }) => !ok);
  if (wrong.length) return <CheckList items={wrong} />;
  return connected(status.state) && status.state !== "ESTOP" ? <CheckList items={[{ key: "all", ok: true, label: text.operate.allReady }]} /> : null;
}

export function SetupPanel() {
  const form = useForm();
  const datasets = useRecording((recording) => recording.datasets);
  const refused = useRecording((recording) => recording.refused);
  const sim = useStatus((status) => status.sim, false);
  const mock = useStatus((status) => status.mock, false);
  const scene = useStatus((status) => status.sim_scene, null) ?? "cube";
  const scenes = useScenes();
  const free = useStatus((status) => status.host?.disk_free_gb ?? null, null);
  const link = usePanel((panel) => panel.link);
  useEffect(() => { if (link === "open") void loadDatasets(); }, [link]);
  const problems = formProblems(form, datasets);
  const rows = appendable(datasets, { sim, mock });
  const same = rows.find(({ name }) => name === form.dataset);
  const suggested = sim ? words.sceneTask[scene] ?? scenes.find(({ name }) => name === scene)?.task : undefined;
  const minutes = form.episodes !== null && form.episode_s !== null ? (form.episodes * form.episode_s) / 60 : null;
  const number = (key: keyof typeof LIMITS, label: string, unit?: string, hint?: string) => (
    <NumberField label={label} value={form[key]} min={LIMITS[key][0]} max={LIMITS[key][1]} unit={unit} hint={hint}
      step={key === "episodes" ? 1 : 0.5} whole={key === "episodes"} onChange={(value) => setForm({ [key]: value })} />);
  return (
    <Panel title={words.setup} tone="glass" actions={<SoundSwitch />}>
      <Segmented label={words.where} value={form.append ? "append" : "new"}
        options={[{ value: "new", label: words.fresh }, { value: "append", label: words.append, disabled: !rows.length }]}
        onChange={(to) => { if (to === "new") { if (form.append) startNew(); } else if (!form.append) addTo(same ?? rows[0]!); }} />
      {form.append
        ? <Field label={words.dataset} error={problems.dataset && words.problems[problems.dataset]}>
            <select value={form.dataset_id} onChange={({ target }) => addTo(rows.find(({ dataset_id }) => dataset_id === target.value)!)}>
              {rows.map((row) => <option key={row.dataset_id} value={row.dataset_id}>{words.row(row.name, row.episodes ?? 0)}</option>)}
            </select></Field>
        : <><Field label={words.name} error={problems.dataset && words.problems[problems.dataset]}>
            <input value={form.dataset} maxLength={64} spellCheck={false} autoComplete="off" onChange={({ target }) => setForm({ dataset: target.value })} /></Field>
          {problems.dataset === "taken" && same && <div><Button size="s" onClick={() => addTo(same)}>{words.addTo}</Button></div>}</>}
      <Field label={words.task} error={problems.task && form.task ? words.problems.task : undefined} hint={form.task ? undefined : words.taskHint}>
        <input value={form.task} maxLength={TASK_LENGTH} onChange={({ target }) => setForm({ task: target.value })} /></Field>
      {suggested && !form.task && <div><Button size="s" onClick={() => setForm({ task: suggested })}>{words.useTask(suggested)}</Button></div>}
      <div className={css.numbers}>{number("episodes", words.episodes)}{number("episode_s", words.length, "s")}{number("countdown_s", words.countdown, "s")}</div>
      {sim && <label className={css.check}>
        <input type="checkbox" checked={form.only_successes} onChange={({ target }) => setForm({ only_successes: target.checked })} />
        <span>{words.onlySuccesses}{form.only_successes && <small>{words.onlySuccessesHint}</small>}</span></label>}
      <label className={css.check}>
        <input type="checkbox" checked={form.review} onChange={({ target }) => setForm({ review: target.checked })} />
        <span>{words.review.option}{form.review && <small>{words.review.optionHint}</small>}</span></label>
      {refused && <p role="alert" className={css.refused}>{refused}</p>}
      <Checks />
      <SaveRestButton />
      <p className={css.fact}>{[minutes !== null && words.estimate(minutes), free !== null && words.free(free)].filter(Boolean).join(" · ")}</p>
    </Panel>
  );
}
