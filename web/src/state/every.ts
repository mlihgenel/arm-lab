/** Asks again `ms` after each answer, while the tab is seen, and at once when returning to it.
 * A slow answer is waited for, so the next question never makes it an old one. Gives back what stops it. */
export function every(ms: number, ask: () => Promise<unknown>): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let on = true, busy = false;
  const wait = () => {
    clearTimeout(timer);
    timer = setTimeout(() => void run(), ms);
  };
  const run = async () => {
    if (!on || busy) return;
    clearTimeout(timer);
    if (!document.hidden) {
      busy = true;
      await ask().catch(() => { /* asked again */ });
      busy = false;
    }
    if (on) wait();
  };
  const shown = () => { if (!document.hidden) void run(); };
  document.addEventListener("visibilitychange", shown);
  wait();
  return () => {
    on = false;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", shown);
  };
}
