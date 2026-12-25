import { useCallback, useEffect, useState } from "react";
import { api } from "../api/http";
import { command, switchable, switching, useRefusal } from "../state/arm";
import { go as goTo } from "../routes";
import { useConfig } from "../state/config";
import { dismiss, notify, useSession, useStatus } from "../state/panel";
import { text } from "../text/en";
import { Button, Dialog, Segmented } from "../ui";

const words = text.disconnect;

function AskDisconnect({ onClose }: { onClose: () => void }) {
  const holding = useStatus((status) => status.state === "IDLE", false);
  const rested = useStatus((status) => status.rest.valid, false);
  const refused = useRefusal("disconnect");
  useEffect(() => { if (refused) onClose(); }, [refused, onClose]); // the arm moves again: an old question
  const go = (park: boolean) => { onClose(); void command("disconnect", { park }); };
  const parks = holding && rested;
  return (
    <Dialog title={words.title} onClose={onClose} actions={<>
      <Button onClick={onClose}>{words.cancel}</Button>
      <Button variant="danger" onClick={() => go(false)}>{words.now}</Button>
      {parks && <Button variant="primary" onClick={() => go(true)}>{words.parkFirst}</Button>}</>}>
      {parks ? words.rest : `${holding ? words.noRest : words.still} ${words.drop}`}
    </Dialog>
  );
}

/** Beside the connection state, never in a menu. The real arm asks how it should let go. */
export function Disconnect() {
  const off = useStatus((status) => ["DISCONNECTED", "CONNECTING"].includes(status.state), true);
  const sim = useStatus((status) => status.sim, false);
  const refused = useRefusal("disconnect");
  const [asking, ask] = useState(false);
  if (off) return null;
  return <>
    <Button variant="quiet" tucked why={refused ?? undefined}
      onClick={() => (sim ? void command("disconnect", { park: false }) : ask(true))}>{words.button}</Button>
    {asking && <AskDisconnect onClose={() => ask(false)} />}
  </>;
}

/** How the real arm lets go before the simulated one takes over. */
function AskSwitch({ onGo, onClose }: { onGo: (leave: "rest" | "release") => void; onClose: () => void }) {
  const state = useStatus((status) => status.state, "DISCONNECTED");
  const rested = useStatus((status) => status.rest.valid, false);
  const over = !switchable(state) || state === "DISCONNECTED";
  useEffect(() => { if (over) onClose(); }, [over, onClose]); // an old question
  const parks = state !== "ERROR" && rested;
  return (
    <Dialog title={text.target.ask} onClose={onClose} actions={<>
      <Button onClick={onClose}>{words.cancel}</Button>
      <Button variant="danger" onClick={() => onGo("release")}>{text.target.now}</Button>
      {parks && <Button variant="primary" onClick={() => onGo("rest")}>{text.target.parkFirst}</Button>}</>}>
      {state === "TELEOP" && `${text.target.teleop} `}
      {parks ? text.target.rest : `${state === "ERROR" ? words.still : words.noRest} ${words.drop}`}
    </Dialog>
  );
}

/** Simulated or real arm. The agent parks, lets go and changes; only the simulated arm connects by itself. */
export function TargetSwitch() {
  const config = useConfig();
  const { operator } = useSession();
  const sim = useStatus((status) => status.sim, false);
  const state = useStatus((status) => status.state, "CONNECTING");
  const changing = useStatus((status) => status.transitioning || switching(status), false);
  const [busy, setBusy] = useState(false);
  const [asking, ask] = useState(false);
  const close = useCallback(() => ask(false), []);
  const bare = config?.needs_setup === true; // only the simulated arm is there
  if (!config?.sim_switch_available && !bare) return null;
  const why = busy || changing ? text.why.wait : !bare && config?.sim_switch ? config.sim_switch : !operator ? text.why.control
    : bare || switchable(state) ? undefined : text.why.states[state];
  async function go(to: "sim" | "real", leave: "rest" | "release" | null) {
    ask(false);
    setBusy(true);
    try {
      await api("/api/target", { method: "POST", body: { to, leave }, timeout: 15_000 });
      dismiss(({ source }) => source === "target");
    } catch (error) { notify({ text: (error as Error).message, source: "target" }); }
    setBusy(false);
  }
  function choose(to: "sim" | "real") {
    if ((to === "sim") === (sim || bare)) return;
    if (bare) return ask(true);
    if (to === "sim" && state !== "DISCONNECTED") ask(true); else void go(to, null);
  }
  return <>
    <Segmented label={text.target.label} value={sim || bare ? "sim" : "real"} disabled={Boolean(why)} title={why} onChange={choose}
      options={[{ value: "sim", label: text.target.sim }, { value: "real", label: text.target.real }]} />
    {asking && bare && <Dialog title={text.target.noArms} onClose={close} actions={<><Button onClick={close}>{words.cancel}</Button>
      <Button variant="primary" onClick={() => { close(); goTo("setup"); }}>{text.target.setUp}</Button></>}>{text.target.noArmsText}</Dialog>}
    {asking && !bare && <AskSwitch onClose={close} onGo={(leave) => void go("sim", leave)} />}
  </>;
}
