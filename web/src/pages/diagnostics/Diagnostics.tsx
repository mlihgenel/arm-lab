import { ClipboardList } from "lucide-react";
import { useEffect, useState } from "react";
import { command, useRefusal } from "../../state/arm";
import { useConfig } from "../../state/config";
import { doctorOf, loadDoctor, useDoctor } from "../../state/doctor";
import { useEvents } from "../../state/events";
import { findings, type Finding, type Tab } from "../../state/health";
import { useHub } from "../../state/hub";
import { useMeasure } from "../../state/measure";
import { usePanel, useStatus } from "../../state/panel";
import { report } from "../../state/report";
import { useRobot } from "../../state/robot";
import { text } from "../../text/en";
import { Button, StatusDot } from "../../ui";
import { Arms } from "./Arms";
import css from "./Diagnostics.module.css";
import { Cameras, Computer, Connection, Log, Loop } from "./Parts";
import { ReportDialog } from "./ReportDialog";
import { Span } from "./Trend";

const words = text.diagnostics;
const TABS = Object.keys(words.tabs) as Tab[];
const PARTS = { arms: Arms, cameras: Cameras, loop: Loop, computer: Computer, connection: Connection };

/** `#/diagnostics/<part>`: what is measured, what is wrong with it, and one way to go on for each problem. */
export default function Diagnostics({ open = "" }: { open?: string }) {
  const tab = TABS.find((one) => one === open) ?? "arms";
  const link = usePanel((panel) => panel.link);
  const { status } = useMeasure();
  const generation = useStatus((now) => now.generation, null);
  const config = useConfig(), robot = useRobot();
  const doctor = doctorOf(useDoctor(), generation);
  const reopen = useRefusal("camera_reconnect");
  const [shown, setShown] = useState<string | null>(null);
  useEffect(() => { if (link === "open" && generation !== null) void loadDoctor(); }, [link, generation]);
  const known = config?.generation === generation ? config : null;
  const found = findings({ link, status, config: known, robot, doctor });
  const marked = new Set(found.filter(({ tone }) => tone === "warn" || tone === "stop").map((one) => one.tab));
  const Part = tab === "log" ? null : PARTS[tab];
  const make = () => {
    const { account } = useHub.getState();
    setShown(report({ status: usePanel.getState().status, found, doctor, events: useEvents.getState().events, names: [config?.host, account?.user, ...(account?.orgs ?? [])].filter((name): name is string => Boolean(name)) }));
  };
  const goOn = ({ fix, tab: to }: Finding) => (fix === "reopen" && !reopen ? <Button size="s" onClick={() => void command("camera_reconnect")}>{text.camera.reopen}</Button>
    : fix === "operate" ? <a href="#/operate">{words.operate}</a> : to && to !== tab ? <a href={`#/diagnostics/${to}`}>{`${words.show}: ${words.tabs[to]}`}</a> : null);
  return (
    <div className={css.page}>
      <div className={css.top}>
        <ul className={css.found} role="status">{found.map((one) => <li key={one.key}><StatusDot tone={one.tone} label={one.text} />{goOn(one)}</li>)}</ul>
        <Button size="s" icon={ClipboardList} onClick={make}>{words.report.open}</Button>
      </div>
      <nav className={css.nav} aria-label={words.nav}>
        {TABS.map((one) => <a key={one} href={`#/diagnostics/${one}`} aria-current={one === tab ? "page" : undefined}>{words.tabs[one]}{marked.has(one) && <span className={css.mark} role="img" aria-label={words.marked}>!</span>}</a>)}
      </nav>
      <div className={css.body}>
        {link !== "open" && status && Part && <p className={css.note}>{words.notNow}</p>}
        {Part ? status && <><Part status={status} config={known} robot={robot} link={link} /><Span /></> : <Log />}
      </div>
      {shown !== null && <ReportDialog said={shown} onClose={() => setShown(null)} />}
    </div>
  );
}
