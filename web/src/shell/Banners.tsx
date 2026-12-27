import type { ReactNode } from "react";
import { useState } from "react";
import { send } from "../api/commands";
import { stop } from "../state/arm";
import { dismiss, notify, usePanel, useSession, useStatus } from "../state/panel";
import { text } from "../text/en";
import { Button, Toast } from "../ui";
import css from "./Banners.module.css";

const SCHEMA = 1; // protocol `v` this panel understands

function Banner({ tone, children, action }: { tone: "warn" | "stop"; children: ReactNode; action?: ReactNode }) {
  return <div role={tone === "stop" ? "alert" : "status"} className={`${css.banner} ${css[tone]}`}><p>{children}</p>{action}</div>;
}

function Unlock() {
  const { operator } = useSession();
  const [busy, setBusy] = useState(false);
  async function unlock() {
    setBusy(true);
    try { await send("estop_reset"); } catch (error) { notify({ text: (error as Error).message }); }
    setBusy(false);
  }
  return <Button size="s" busy={busy} why={operator ? undefined : text.banner.unlockWhy} onClick={() => void unlock()}>{text.banner.unlock}</Button>;
}

/** What the person must know now, on every page, and the answers to what was pressed. */
export function Banners({ floating = false }: { floating?: boolean }) {
  const { link } = useSession();
  const updated = usePanel((panel) => panel.updated);
  const notices = usePanel((panel) => panel.notices);
  const state = useStatus((status) => status.state as string, "");
  const stale = useStatus((status) => status.worker_stale, false);
  const setup = useStatus((status) => status.mode === "setup", false); // its page says what the message says
  const version = useStatus((status) => status.v, SCHEMA);
  const hint = useStatus((status) => status.failure_hint, null);
  const message = useStatus((status) => status.message, null);
  const camera = useStatus((status) => status.camera.problem, null);
  const assistant = useStatus((status) => status.assistant.moving, null);
  const [dismissed, setDismissed] = useState("");
  if (dismissed && message !== dismissed) setDismissed(""); // the same may come again later
  const said = message && message !== camera && message !== dismissed && state !== "ERROR" && !setup ? message : "";
  const unswitched = useStatus((status) => (status.switch?.step === "failed" ? status.switch.message : null), null);
  const reload = <Button size="s" onClick={() => location.reload()}>{text.banner.reload}</Button>;
  return (
    <div className={css.banners} data-floating={floating || undefined}>
      {link === "lost" && <Banner tone="stop">{text.banner.lost}</Banner>}
      {updated ? <Banner tone="warn" action={reload}>{text.banner.updated}</Banner>
        : version !== SCHEMA && <Banner tone="warn" action={reload}>{text.banner.version}</Banner>}
      {link === "open" && <>
        {stale && <Banner tone="stop">{text.banner.stale}</Banner>}
        {state === "ESTOP" && setup ? <Banner tone="stop">{text.setup.estopCarry}</Banner> : state === "ESTOP" && <Banner tone="stop" action={<Unlock />}>{text.banner.estop} {hint && text.hints[hint]}</Banner>}
        {state === "ERROR" && <Banner tone="stop" action={<a href="#/diagnostics">{text.banner.look}</a>}>{[hint && text.hints[hint], message].filter(Boolean).join(" ") || text.banner.error}</Banner>}
        {assistant && !stale && <Banner tone="warn" action={<Button size="s" onClick={() => void stop()}>{text.stop.label}</Button>}>{text.assistant.moving(assistant)}</Banner>}
        {/* A switch that ended with a problem of the arm has the same words. */}
        {unswitched && state !== "ESTOP" && !(state === "ERROR" && unswitched === message) && <Banner tone="warn">{unswitched}</Banner>}
        {said && !stale && <Banner tone="warn" action={<Button size="s" onClick={() => setDismissed(said)}>{text.ui.dismiss}</Button>}>{said}</Banner>}
      </>}
      {notices.map((notice) => <Toast key={notice.id} tone={notice.tone} text={notice.text} sticky={notice.sticky}
        onDismiss={() => dismiss(({ id }) => id === notice.id)} />)}
    </div>
  );
}
