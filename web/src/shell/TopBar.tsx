import { Moon, Sun } from "lucide-react";
import { openAssistantWindow } from "../chat/assistantUi";
import { STAGE_PAGES, type Page } from "../routes";
import { control, useSession, useStatus } from "../state/panel";
import { usePrefs } from "../state/prefs";
import { recordingNow } from "../state/recording";
import { stateName } from "../state/stateName";
import { setTheme, useDark } from "../state/theme";
import { text } from "../text/en";
import { Button, Menu, StatusDot, type Tone } from "../ui";
import { Disconnect, TargetSwitch } from "./ArmLink";
import { EstopButton } from "./EstopButton";
import { GripperMark } from "./Logo";
import css from "./TopBar.module.css";
import { useWidth } from "./useWidth";

const TONES: Record<string, Tone> = { DISCONNECTED: "off", CONNECTING: "warn", PARKING: "warn", ERROR: "stop", ESTOP: "stop" };

function Connection() {
  const { link } = useSession();
  const state = useStatus((status) => status.state as string, "");
  const name = useStatus(stateName, "");
  if (link !== "open") return <StatusDot tone={link === "lost" ? "stop" : "off"} label={text.link[link]} />;
  return <StatusDot tone={TONES[state] ?? "ok"} label={name} />;
}

function Control() {
  const { link, operator, controlFree } = useSession();
  const wide = useWidth(1200);
  if (link !== "open") return null;
  if (operator) return <Menu label={wide ? text.control.have : text.control.haveShort} items={[{ label: text.control.release, run: () => void control("release") }]} />;
  if (controlFree) return <Button size="m" onClick={() => void control("take")}>{text.control.take}</Button>;
  return <span className={css.other}>{wide ? text.control.other : text.control.otherShort}</span>;
}

/** Settings has the third choice: as the system. */
function ThemeButton() {
  const dark = useDark();
  const label = dark ? text.toLight : text.toDark;
  return <Button variant="quiet" icon={dark ? Sun : Moon} aria-label={label} title={label} className={css.icon} onClick={() => setTheme(dark ? "light" : "dark")} />;
}

/** A recording goes on when its page is left: every other page says so. */
function RunningRecording() {
  const label = useStatus((status) => (recordingNow(status)
    ? text.record.running((status.job.episode ?? 0) + 1, status.job.episodes_total ?? 0) : ""), "");
  return label ? <a className={css.recording} href="#/record">{label}</a> : null;
}

export function TopBar({ page, floating }: { page: Page; floating: boolean }) {
  const setup = useStatus((status) => status.mode === "setup", false); // no arm is connected in it
  const wide = useWidth(900);
  const form = usePrefs((prefs) => prefs.assistantForm);
  const askTop = !setup && page !== "setup" && wide && !STAGE_PAGES.includes(page) && form === "dock";
  return (
    <header className={css.bar} data-floating={floating || undefined}>
      <h1>{text.pages[page]}</h1>
      <span className={css.space} />
      {page !== "record" && <RunningRecording />}
      {STAGE_PAGES.includes(page) && <div className={css.target}><TargetSwitch /></div>}
      {askTop && (
        <button type="button" className={css.askTop} aria-label={text.chat.window.openTop} title={text.chat.window.openTop} onClick={openAssistantWindow}>
          <GripperMark size={28} />
        </button>
      )}
      <div className={css.group}><ThemeButton /></div>
      <div className={css.group}><span className={css.connection}><Connection /></span>{!setup && <Disconnect />}<Control /></div>
      <EstopButton />
    </header>
  );
}
