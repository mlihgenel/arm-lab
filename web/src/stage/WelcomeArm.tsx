import { Eye, Grab, Hand, Music, Pause, PersonStanding, Play, type LucideIcon } from "lucide-react";
import { useEffect, useMemo, useRef, type KeyboardEvent } from "react";
import type { SafeArea } from "../shell/safeArea";
import { connected } from "../state/arm";
import { usePanel } from "../state/panel";
import { setPrefs, usePrefs } from "../state/prefs";
import { text } from "../text/en";
import { Button } from "../ui";
import css from "./WelcomeArm.module.css";
import stage from "./Stage.module.css";
import type { MotionName } from "./three/motions";
import { useLiveRenderer } from "./useLiveRenderer";
import { useRendererState } from "./useRenderer";

const words = text.home.moves;
const MOVES: [MotionName, LucideIcon][] = [["wave", Hand], ["bow", PersonStanding], ["look", Eye], ["pick", Grab], ["dance", Music]];
const BUTTONS_PX = { beside: 132, below: 108 }; // what the buttons take, at the right or under the arm

/** The arm on Home: large, and in the pose of the real one while it is connected. Otherwise the drawing
 * moves a little, and shows what the buttons say: a simulated arm is seen on Operate, and nobody is
 * hurt by one that moves otherwise here. No button here reaches an arm. */
export function WelcomeArm({ covered, beside }: { covered: SafeArea; beside: boolean }) {
  const host = useRef<HTMLDivElement>(null);
  const renderer = useLiveRenderer(true);
  const state = useRendererState();
  // While the link is lost nobody knows what the arm does: the drawing does not play then.
  const free = usePanel(({ link, status }) => link === "open" && status !== null && (status.sim || status.state === "DISCONNECTED"));
  const known = usePanel(({ link, status }) => link === "open" && status !== null && connected(status.state));
  const { sway, graphics } = usePrefs();
  const sways = sway ?? (graphics !== "low" && !matchMedia("(prefers-reduced-motion: reduce)").matches);
  const area = useMemo(() => (beside ? { ...covered, right: covered.right + BUTTONS_PX.beside } : { ...covered, bottom: covered.bottom + BUTTONS_PX.below }), [covered, beside]);
  useEffect(() => {
    const element = host.current!;
    renderer?.welcome(true);
    renderer?.attach(element);
    return () => { renderer?.detach(element); renderer?.welcome(false); };
  }, [renderer]);
  useEffect(() => { renderer?.setSafeArea(area); }, [renderer, area]);
  useEffect(() => { renderer?.setPlay(free, sways); }, [renderer, free, sways]);

  const turn = (event: KeyboardEvent) => { if (event.key.startsWith("Arrow") && !event.shiftKey && renderer?.key(event.key)) event.preventDefault(); };
  return <>
    <div ref={host} role="img" tabIndex={state === "ready" ? 0 : -1} aria-label={text.home.arm} className={`${stage.canvas} ${css.arm}`} onKeyDown={turn}>
      {state === "none" && <img src="/static/assets/so101/follower.webp" alt="" style={{ inset: `${covered.top}px ${covered.right}px ${covered.bottom}px ${covered.left}px` }} />}
    </div>
    {state === "ready" && (free || known) && <div className={css.moves} data-beside={beside || undefined} style={beside ? { top: covered.top + 16, bottom: covered.bottom + 16 } : undefined}>
      {free ? <>
        <div role="group" aria-label={words.title} className={css.buttons}>
          {MOVES.map(([name, icon]) => <Button key={name} variant="quiet" size="s" icon={icon} onClick={() => renderer?.play(name)}>{words[name]}</Button>)}
          <Button variant="quiet" size="s" icon={sways ? Pause : Play} onClick={() => setPrefs({ sway: !sways })}>{sways ? words.rest : words.sway}</Button>
        </div>
        <p>{words.only}</p></> : <p>{words.now}</p>}
    </div>}
  </>;
}
