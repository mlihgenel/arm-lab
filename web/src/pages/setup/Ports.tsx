import { RefreshCw } from "lucide-react";
import { launcherUrl } from "../../api/session";
import { ChangeDevice } from "../../shell/ChangeDevice";
import { identify, refreshPorts, resetPorts } from "../../state/setup";
import { portCard, portLabel, ROLES, type Role, type SetupState } from "../../state/setupRules";
import { text } from "../../text/en";
import { Button, Panel, StatusDot } from "../../ui";
import css from "./Setup.module.css";

const words = text.setup;
export interface Part { setup: SetupState; off: boolean }

export function Ports({ setup, off }: Part) {
  const { ports, leavable, portBusy } = setup;
  return <>
    <header className={css.head}><h2>{words.portsTitle}</h2><p>{words.portsHelp}</p></header>
    <div className={css.arms}>{ROLES.map((role) => <Arm key={role} role={role} setup={setup} off={off} />)}</div>
    <Panel title={words.allPorts(ports.length)} collapsible closed={ports.length > 0}>
      {ports.length ? <ul className={css.list}>{ports.map((port) => <li key={port.device}><span><code className={css.path}>{portLabel(port)}</code><small>{port.description}</small></span></li>)}</ul> : <p>{words.noPorts}</p>}
      <div className={css.row}><Button size="s" icon={RefreshCw} onClick={() => void refreshPorts()}>{words.refresh}</Button>
        <Button size="s" disabled={off || portBusy} onClick={() => void resetPorts()}>{words.resetPorts}</Button></div>
    </Panel>
    {!leavable && launcherUrl() && <ChangeDevice />}
    {!leavable && <p className={css.hint}>{words.noArms} <code>{words.noArmsCommand}</code></p>}
  </>;
}

function Arm({ role, setup, off }: Part & { role: Role }) {
  const { state, chip, main, say } = portCard(setup, role), port = setup.roles[role], error = setup.portError[role];
  const [label, step] = state === "pull" ? [words.cableOut, "removed"] as const : state === "back" ? [words.cableBack, "returned"] as const : [port ? words.again : words.startFind, "start"] as const;
  return (
    <section className={css.card} data-now={main || undefined}>
      <header><h3>{words[role]}</h3><StatusDot tone={state === "found" ? "ok" : say ? "warn" : "off"} label={chip} /></header>
      <p className={css.hint}>{words.armOf[role]}</p>
      <p role="status">{say || (port ? <code className={css.path}>{portLabel(port)}</code> : null)}</p>
      {error && <p role="alert" className={css.bad}>{error}</p>}
      <Button variant={main ? "primary" : "default"} disabled={off || setup.portBusy} onClick={() => void identify(role, step)}>{label}</Button>
    </section>
  );
}
