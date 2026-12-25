import { Pause, Play } from "lucide-react";
import { useCallback, useEffect, useMemo, useState, useSyncExternalStore } from "react";
import type { EpisodeRow } from "../../api/episodes";
import { RecordedArm } from "../../stage/RecordedArm";
import { jointName, useJoints, valuesAt } from "../../state/episodes";
import { useRobot } from "../../state/robot";
import { text } from "../../text/en";
import { Button, Segmented } from "../../ui";
import { Clip } from "./Clip";
import css from "./Episodes.module.css";
import { JointCharts } from "./JointCharts";
import { Timeline } from "./timeline";
import { usePlayerKeys } from "./usePlayerKeys";

const words = text.episodes;
const RATES = [0.25, 0.5, 1, 2].map((rate) => ({ value: String(rate), label: words.rate(rate) }));
const NOTHING = { command: {}, measured: {} };

interface Props { dataset: string; row: EpisodeRow; fps: number; cameras: string[]; onStep: (by: number) => void }

/** One episode. Video, arm and charts show the same frame, whichever of them is moved. */
export function Player({ dataset, row, fps, cameras, onStep }: Props) {
  const [timeline] = useState(() => new Timeline(row.length, fps));
  const { frame, playing, rate } = useSyncExternalStore(timeline.subscribe, () => timeline.now);
  const { joints, failed } = useJoints(dataset, row.index);
  const robot = useRobot();
  useEffect(() => () => timeline.close(), [timeline]);
  usePlayerKeys(timeline, onStep);
  const now = useMemo(() => (joints ? valuesAt(joints, frame) : NOTHING), [joints, frame]);
  const seek = useCallback((seconds: number) => timeline.seek(seconds * fps), [timeline, fps]);
  const [seconds, end] = [frame / fps, (row.length - 1) / fps];
  const names = useMemo(() => joints?.detail.joints.map(jointName) ?? [], [joints]);
  const known = joints && robot && names.length === robot.joints.length && robot.joints.every(({ name }) => names.includes(name));
  return <>
    <div className={css.media}>
      {cameras.map((camera) => <Clip key={camera} dataset={dataset} index={row.index} camera={camera} timeline={timeline} />)}
      {!cameras.length && <div className={css.tile}><p className={css.waiting}>{words.noCamera}</p></div>}
      <div className={css.arm} data-arm>
        {known ? <RecordedArm joints={names} measured={now.measured} command={now.command} gripperTurn={joints.detail.gripper_turn} label={words.arm} />
          : <p className={css.waiting}>{failed || (joints && robot ? words.other : words.reading)}</p>}
      </div>
    </div>
    <div className={css.transport}>
      <Button variant="primary" icon={playing ? Pause : Play} aria-label={playing ? words.pause : words.play} title={`${playing ? words.pause : words.play} (K)`} onClick={() => timeline.toggle()} />
      <input type="range" aria-label={words.time} aria-valuetext={words.at(seconds, end)} min={0} max={row.length - 1} step={1} value={frame}
        style={{ "--done": `${(frame / Math.max(1, row.length - 1)) * 100}%` } as React.CSSProperties} onChange={(event) => timeline.seek(Number(event.target.value))} />
      <output className={css.clock}>{words.at(seconds, end)}</output>
      <Segmented label={words.speed} value={String(rate)} options={RATES} onChange={(next) => timeline.setRate(Number(next))} />
    </div>
    {joints && <>
      <p className={css.legend}><span><i data-tone="accent" aria-hidden />{words.command}</span><span><i aria-hidden />{words.measured}</span><span className={css.keys}>{words.keys}</span></p>
      <JointCharts joints={joints} robot={robot} now={now} seconds={seconds} onSeek={seek} /></>}
  </>;
}
