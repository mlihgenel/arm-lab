import { useEffect, useState } from "react";
import { api } from "../api/http";
import { command, useRefusal } from "../state/arm";
import { useConfig } from "../state/config";
import { notify, useSession, useStatus } from "../state/panel";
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

/** Simulated or real arm. Switching connects and moves nothing. */
export function TargetSwitch() {
  const config = useConfig();
  const { operator } = useSession();
  const sim = useStatus((status) => status.sim, false);
  const state = useStatus((status) => status.state, "CONNECTING");
  const changing = useStatus((status) => status.transitioning, false);
  const [busy, setBusy] = useState(false);
  if (!config?.sim_switch_available) return null;
  const why = busy || changing ? text.why.wait : config.sim_switch ? config.sim_switch : !operator ? text.why.control
    : state === "ESTOP" ? text.why.states.ESTOP : state !== "DISCONNECTED" ? text.why.disconnect : undefined;
  async function change(to: "sim" | "real") {
    if ((to === "sim") === sim) return;
    setBusy(true);
    try { await api("/api/sim", { method: "POST", body: { sim: to === "sim" }, timeout: 15_000 }); } catch (error) {
      notify({ text: (error as Error).message, source: "target" });
    }
    setBusy(false);
  }
  return <Segmented label={text.target.label} value={sim ? "sim" : "real"} disabled={Boolean(why)} title={why} onChange={(to) => void change(to)}
    options={[{ value: "sim", label: text.target.sim }, { value: "real", label: text.target.real }]} />;
}
