import { useState } from "react";
import { api } from "../../api/http";
import type { PanelStatus } from "../../api/types.gen";
import { notify, usePanel, useSession } from "../../state/panel";
import { sceneTitle } from "../../state/scenes";
import { text } from "../../text/en";
import { Button, Progress } from "../../ui";
import { MainButton } from "./Dock";
import css from "./Operate.module.css";

const words = text.replay;

function notes({ replay, sim_scene }: PanelStatus): string[] {
  if (replay.ended && replay.message) return [replay.message];
  const all = replay.notes.map((note) => (note === "scene" && replay.scene && replay.scene !== (sim_scene ?? "cube")
    ? words.otherScene(sceneTitle(replay.scene)) : words.notes[note] ?? note));
  return replay.ended ? [words.ended[replay.ended] ?? "", ...all] : all;
}

/** A recorded episode that is loaded for the simulated arm: go to its start, then play. */
export function ReplayDock({ settled }: { settled: boolean }) {
  const status = usePanel((panel) => panel.status);
  const { operator } = useSession();
  const [busy, setBusy] = useState(false);
  if (!status?.replay.id) return null;
  const { replay, state, job } = status;
  const step = ["DISCONNECTED", "ERROR"].includes(state) ? "connect" : state === "IDLE" ? (replay.at_start ? "start" : "home") : null;
  const playing = state === "REPLAY";
  const now = playing ? (job.phase === "placing" ? words.placing : words.playing)
    : state === "PARKING" ? words.moving : state === "CONNECTING" ? text.operate.states.CONNECTING : state === "ESTOP" ? text.why.states.ESTOP : step ? words.stepNotes[step] : "";
  async function close() {
    setBusy(true);
    try { await api("/api/replay/unload", { method: "POST", body: {} }); } catch (error) { notify({ text: (error as Error).message }); }
    setBusy(false);
  }
  return <>
    <div className={css.doing} role="status">
      <strong>{words.title(replay.dataset ?? "", (replay.episode ?? 0) + 1)}</strong>
      {now && <span>{now}</span>}
      {!playing && notes(status).map((note) => <span key={note}>{note}</span>)}
      {playing && job.duration_s && <Progress label={words.time(job.elapsed_s ?? 0, job.duration_s)} value={Math.min(1, (job.elapsed_s ?? 0) / job.duration_s)} />}
    </div>
    {!playing && operator && <Button size="l" variant="quiet" busy={busy} onClick={() => void close()}>{words.close}</Button>}
    {step && <MainButton settled={settled} action={{
      connect: { type: "connect" as const, label: words.steps.connect },
      home: { type: "replay_home" as const, label: words.steps.home, args: { replay: replay.id } },
      start: { type: "replay_start" as const, label: words.steps.start, args: { replay: replay.id } },
    }[step]} />}
  </>;
}
