import { Undo2 } from "lucide-react";
import { useState } from "react";
import { STAGE_PAGES, type Page } from "../routes";
import { control, useSession, useStatus } from "../state/panel";
import { recordingNow } from "../state/recording";
import { text } from "../text/en";
import { Button, Dialog, Menu, StatusDot, type Tone } from "../ui";
import { Disconnect, TargetSwitch } from "./ArmLink";
import { EstopButton } from "./EstopButton";
import css from "./TopBar.module.css";
import { useWidth } from "./useWidth";

const TONES: Record<string, Tone> = { DISCONNECTED: "off", CONNECTING: "warn", PARKING: "warn", ERROR: "stop", ESTOP: "stop" };

function Connection() {
  const { link } = useSession();
  const state = useStatus((status) => status.state as string, "");
  if (link !== "open") return <StatusDot tone={link === "lost" ? "stop" : "off"} label={text.link[link]} />;
  return <StatusDot tone={TONES[state] ?? "ok"} label={text.states[state] ?? state} />;
}

function Control() {
  const { link, operator, controlFree } = useSession();
  const wide = useWidth(1200);
  if (link !== "open") return null;
  if (operator) return <Menu label={wide ? text.control.have : text.control.haveShort} items={[{ label: text.control.release, run: () => void control("release") }]} />;
  if (controlFree) return <Button size="m" onClick={() => void control("take")}>{text.control.take}</Button>;
  return <span className={css.other}>{wide ? text.control.other : text.control.otherShort}</span>;
}

/** Leads to `/` with a full page load: the socket closes. A running model stops then, teleop goes on. */
export function CurrentPanel({ page }: { page: Page }) {
  const [asking, ask] = useState(false);
  const wide = useWidth(1200);
  const there = { operate: "control", home: "control", scenes: "simulation" }[page as string] ?? page;
  return <>
    {wide ? <Button variant="quiet" onClick={() => ask(true)}>{text.current.open}</Button>
      : <Button variant="quiet" icon={Undo2} aria-label={text.current.open} title={text.current.open} className={css.icon} onClick={() => ask(true)} />}
    {asking && <Dialog title={text.current.ask} onClose={() => ask(false)} actions={<>
      <Button onClick={() => ask(false)}>{text.current.stay}</Button>
      <Button variant="primary" onClick={() => location.assign(`/#/${there}`)}>{text.current.go}</Button></>}>
      {text.current.warning}</Dialog>}
  </>;
}

/** A recording goes on when its page is left: every other page says so. */
function RunningRecording() {
  const label = useStatus((status) => (recordingNow(status)
    ? text.record.running((status.job.episode ?? 0) + 1, status.job.episodes_total ?? 0) : ""), "");
  return label ? <a className={css.recording} href="#/record">{label}</a> : null;
}

export function TopBar({ page, floating }: { page: Page; floating: boolean }) {
  const setup = useStatus((status) => status.mode === "setup", false); // no arm is connected in it
  return (
    <header className={css.bar} data-floating={floating || undefined}>
      <h1>{text.pages[page]}</h1>
      <span className={css.space} />
      {page !== "record" && <RunningRecording />}
      {STAGE_PAGES.includes(page) && <div className={css.target}><TargetSwitch /></div>}
      <div className={css.group}><CurrentPanel page={page} /></div>
      <div className={css.group}><span className={css.connection}><Connection /></span>{!setup && <Disconnect />}<Control /></div>
      <EstopButton />
    </header>
  );
}
