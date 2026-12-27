import { useState } from "react";
import { command } from "../../state/arm";
import { useAssistantList } from "../../state/assistant";
import { useSession, useStatus } from "../../state/panel";
import { text } from "../../text/en";
import { Panel, Segmented } from "../../ui";
import css from "./Operate.module.css";

const words = text.assistant;

/** A person lets AI apps move the simulated arm. The agent asks for it before every movement. */
export function AssistantPanel() {
  const { operator } = useSession();
  const allowed = useStatus((status) => status.assistant.allowed, false);
  const locked = useStatus((status) => status.state === "ESTOP", false);
  const { rows } = useAssistantList("keys");
  const [busy, setBusy] = useState(false);
  if (!allowed && !rows?.some(({ access }) => access === "act")) return null;
  const why = !operator ? text.why.control : locked && !allowed ? text.why.states.ESTOP : undefined;
  async function change(on: boolean) {
    setBusy(true);
    await command("assistant_allow", { on });
    setBusy(false);
  }
  return (
    <Panel title={words.title} tone="glass" collapsible>
      <div className={css.choice}><span>{words.allow}</span>
        <Segmented label={words.allow} value={allowed ? "on" : "off"} disabled={Boolean(why) || busy} title={why}
          options={[{ value: "off", label: words.off }, { value: "on", label: words.on }]}
          onChange={(next) => { if ((next === "on") !== allowed) void change(next === "on"); }} /></div>
      <p className={css.note}>{allowed ? words.ends : words.hint}</p>
    </Panel>
  );
}
