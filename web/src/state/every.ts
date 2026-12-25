/** Asks again `ms` after each answer, while the tab is seen. A slow answer is waited for, so the
 * next question never makes it an old one. Gives back what stops it. */
export function every(ms: number, ask: () => Promise<unknown>): () => void {
  let timer: ReturnType<typeof setTimeout>;
  let on = true;
  const wait = () => {
    timer = setTimeout(async () => {
      if (!document.hidden) await ask().catch(() => { /* asked again */ });
      if (on) wait();
    }, ms);
  };
  wait();
  return () => { on = false; clearTimeout(timer); };
}
