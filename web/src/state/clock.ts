import { useEffect, useRef, useState } from "react";
import { usePanel, useStatus } from "./panel";

const TICK_MS = 100;
/** Seconds spent in the running phase, counted on between two messages of the agent. */
export function usePhaseClock(active = true): number {
  const [shown, setShown] = useState(0);
  const open = usePanel(({ link }) => link === "open"); // without the agent nobody knows whether it goes on
  const running = useStatus((status) => Boolean(status.job.timer_running), false) && open && active;
  const until = useRef({ phase: "", last: 0 }); // kept when the link is lost: the time does not jump back
  useEffect(() => {
    if (!active) return;
    let base = 0;
    let at = 0;
    const show = () => {
      const now = base + (running ? (performance.now() - at) / 1000 : 0);
      until.current.last = Math.max(until.current.last, now); // a late message never turns the clock back
      setShown(until.current.last);
    };
    const take = () => {
      const job = usePanel.getState().status?.job;
      const now = `${job?.phase_token} ${job?.phase}`;
      if (now !== until.current.phase) until.current = { phase: now, last: 0 };
      base = job?.elapsed_s ?? job?.save_elapsed_s ?? 0;
      at = performance.now();
      show();
    };
    take();
    const off = usePanel.subscribe((panel, before) => { if (panel.status !== before.status) take(); });
    const timer = running ? setInterval(show, TICK_MS) : undefined;
    return () => { off(); clearInterval(timer); };
  }, [active, running]);
  return shown;
}
