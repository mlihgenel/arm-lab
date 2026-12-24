import { useState } from "react";
import type { Page } from "../routes";
import { control, useSession, useStatus } from "../state/panel";
import { text } from "../text/en";
import { Button, Dialog, Menu, StatusDot, type Tone } from "../ui";
import { EstopButton } from "./EstopButton";
import css from "./TopBar.module.css";

const TONES: Record<string, Tone> = { DISCONNECTED: "off", CONNECTING: "warn", PARKING: "warn", ERROR: "stop", ESTOP: "stop" };

function Connection() {
  const { link } = useSession();
  const state = useStatus((status) => status.state as string, "");
  if (link !== "open") return <StatusDot tone={link === "lost" ? "stop" : "off"} label={text.link[link]} />;
  return <StatusDot tone={TONES[state] ?? "ok"} label={text.states[state] ?? state} />;
}

function Control() {
  const { link, operator, controlFree } = useSession();
  if (link !== "open") return null;
  if (operator) return <Menu label={text.control.have} items={[{ label: text.control.release, run: () => void control("release") }]} />;
  if (controlFree) return <Button size="m" onClick={() => void control("take")}>{text.control.take}</Button>;
  return <span className={css.other}>{text.control.other}</span>;
}

/** Leads to `/` with a full page load: the socket closes and the agent stops the arm. */
export function CurrentPanel({ page }: { page: Page }) {
  const [asking, ask] = useState(false);
  const there = { operate: "control", home: "control", scenes: "simulation" }[page as string] ?? page;
  return <>
    <Button variant="quiet" onClick={() => ask(true)}>{text.current.open}</Button>
    {asking && <Dialog title={text.current.ask} onClose={() => ask(false)} actions={<>
      <Button onClick={() => ask(false)}>{text.current.stay}</Button>
      <Button variant="primary" onClick={() => location.assign(`/#/${there}`)}>{text.current.go}</Button></>}>
      {text.current.warning}</Dialog>}
  </>;
}

export function TopBar({ page, floating }: { page: Page; floating: boolean }) {
  return (
    <header className={css.bar} data-floating={floating || undefined}>
      <h1>{text.pages[page]}</h1>
      <span className={css.space} />
      <div className={css.group}><CurrentPanel page={page} /></div>
      <div className={css.group}><span className={css.connection}><Connection /></span><Control /></div>
      <EstopButton />
    </header>
  );
}
