import { useEffect, useState } from "react";
import { usePanel, useStatus } from "./panel";

const TICK_MS = 100;
/** Seconds spent in the running phase, counted on between two messages of the agent. */
export function usePhaseClock(): number {
  const [shown, setShown] = useState(0);
  const open = usePanel(({ link }) => link === "open"); // without the agent nobody knows whether it goes on
  const running = useStatus((status) => Boolean(status.job.timer_running), false) && open;
  useEffect(() => {
    let phase = "";
    let base = 0;
    let at = 0;
    let last = 0;
    const show = () => {
      const now = base + (running ? (performance.now() - at) / 1000 : 0);
      last = Math.max(last, now); // a late message never turns the clock back
      setShown(last);
    };
    const take = () => {
      const job = usePanel.getState().status?.job;
      const now = `${job?.phase_token} ${job?.phase}`;
      if (now !== phase) { phase = now; last = 0; }
      base = job?.elapsed_s ?? job?.save_elapsed_s ?? 0;
      at = performance.now();
      show();
    };
    take();
    const off = usePanel.subscribe((panel, before) => { if (panel.status !== before.status) take(); });
    const timer = running ? setInterval(show, TICK_MS) : undefined;
    return () => { off(); clearInterval(timer); };
  }, [running]);
  return shown;
}
