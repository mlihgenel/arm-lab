import { useEffect, useRef } from "react";
import { live } from "../../api/live";
import type { RobotJoint } from "../../api/types.gen";
import { connected } from "../../state/arm";
import { movableNow } from "../../state/byHand";
import { usePanel, useStatus } from "../../state/panel";
import { useRobot } from "../../state/robot";
import { text } from "../../text/en";
import { Panel } from "../../ui";
import { JointSlider } from "./JointSlider";
import css from "./Operate.module.css";

const words = text.operate;
const RANGE: Record<RobotJoint["unit"], [number, number]> = { deg: [-180, 180], percent: [0, 100], m_s: [-1, 1], deg_s: [-180, 180] };
const FAR = 5; // of an angle in degrees, or of the gripper in percent
const share = (value: number, unit: RobotJoint["unit"]) => {
  const [low, high] = RANGE[unit];
  return Math.min(100, Math.max(0, (100 * (value - low)) / (high - low)));
};

function JointRow({ joint }: { joint: RobotJoint }) {
  const { name, title, unit } = joint;
  const row = useRef<HTMLDivElement>(null);
  const open = usePanel(({ link }) => link === "open");
  const on = useStatus((status) => connected(status.state), false) && open;
  const rest = useStatus((status) => (status.rest.valid ? status.rest.positions[name] : undefined), undefined);
  const low = useStatus((status) => (movableNow(status) ? status.movable?.[name]?.[0] : undefined), undefined);
  const high = useStatus((status) => (movableNow(status) ? status.movable?.[name]?.[1] : undefined), undefined);
  const slides = low !== undefined && high !== undefined; // the leader is not asked then
  // Written past React: thirty times a second for each joint.
  useEffect(() => {
    const [fill, tick, arm, leader, apart] = ["fill", "tick", "arm", "leader", "apart"].map((part) => row.current!.querySelector<HTMLElement>(`[data-part=${part}]`)!);
    const zero = share(0, unit);
    const write = (now: number | undefined, wanted: number | undefined) => {
      const at = now === undefined ? zero : share(now, unit);
      fill!.style.left = `${Math.min(at, zero)}%`;
      fill!.style.width = `${Math.abs(at - zero)}%`;
      tick!.hidden = wanted === undefined;
      if (wanted !== undefined) tick!.style.left = `${share(wanted, unit)}%`;
      arm!.textContent = now?.toFixed(1) ?? words.none;
      leader!.textContent = wanted?.toFixed(1) ?? words.none;
      const off = now === undefined || wanted === undefined ? undefined : Number((now - wanted).toFixed(1));
      apart!.textContent = off === undefined ? words.none : `${off > 0 ? "+" : off < 0 ? "−" : ""}${Math.abs(off).toFixed(1)}`;
      apart!.toggleAttribute("data-far", off !== undefined && Math.abs(off) >= FAR && (unit === "deg" || unit === "percent"));
    };
    write(undefined, undefined);
    return on ? live.joints(({ follower, leader: asked }) => write(follower[name], slides ? undefined : asked[name])) : undefined;
  }, [name, unit, on, slides]);
  return (
    <div ref={row} role="row" className={css.joint}>
      <span role="rowheader">{title}</span>
      <span role="cell" className={css.number} data-part="arm" />
      <span role="cell" className={css.asked} data-part="leader" />
      <span role="cell" className={css.apart} data-part="apart" />
      {slides && <JointSlider joint={joint} low={low} high={high} />}
      <span aria-hidden hidden={slides} className={css.track}>
        <span className={css.fill} data-part="fill" />
        {rest !== undefined && <span className={css.restMark} title={words.rest0} style={{ left: `${share(rest, unit)}%` }} />}
        <span className={css.tick} data-part="tick" />
      </span>
    </div>
  );
}

export function JointsPanel() {
  const robot = useRobot();
  return (
    <Panel title={words.joints} tone="glass" collapsible>
      <div role="table" aria-label={words.joints} className={css.joints}>
        <div role="row" className={`${css.joint} ${css.jointHead}`}>
          <span role="columnheader">{words.joint}</span><span role="columnheader" className={css.number}>{words.follower}</span>
          <span role="columnheader" className={css.asked}>{words.leader}</span>
          <span role="columnheader" className={css.apart} title={words.apartHint}>{words.apart}</span>
        </div>
        {robot?.joints.map((joint) => <JointRow key={joint.name} joint={joint} />)}
      </div>
    </Panel>
  );
}
