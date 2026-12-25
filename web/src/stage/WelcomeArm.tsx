import { useEffect, useRef } from "react";
import type { SafeArea } from "../shell/safeArea";
import { text } from "../text/en";
import css from "./Stage.module.css";
import { useLiveRenderer } from "./useLiveRenderer";
import { useRendererState } from "./useRenderer";

/** The arm on Home: large, in the pose of the real one while it is connected. It is only looked at,
 * so the page can be scrolled over it. */
export function WelcomeArm({ covered }: { covered: SafeArea }) {
  const host = useRef<HTMLDivElement>(null);
  const renderer = useLiveRenderer(true);
  const state = useRendererState();
  useEffect(() => {
    const element = host.current!;
    renderer?.welcome(true);
    renderer?.attach(element);
    return () => { renderer?.detach(element); renderer?.welcome(false); };
  }, [renderer]);
  useEffect(() => { renderer?.setSafeArea(covered); }, [renderer, covered]);
  return (
    <div ref={host} role="img" aria-label={text.home.arm} className={`${css.canvas} ${css.welcome}`}>
      {state === "none" && <img src="/static/assets/so101/follower.webp" alt="" style={{ inset: `${covered.top}px ${covered.right}px ${covered.bottom}px ${covered.left}px` }} />}
    </div>
  );
}
