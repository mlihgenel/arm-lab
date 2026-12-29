import { useEffect, useState } from "react";
import { useKeepPage } from "../../chat/panelOpen";
import { changeChat, readChat, useChat } from "../../state/chat";
import { usePanel, useSession } from "../../state/panel";
import { text } from "../../text/en";
import { Button, Field, Panel } from "../../ui";
import css from "./Settings.module.css";

const words = text.chat.settings;
const [LEAST, MOST] = [1, 500];

/** The model, the monthly limit and the pictures of the assistant beside the arm. Its key is only given in a terminal. */
export function PanelAssistant() {
  const { operator } = useSession();
  const link = usePanel((panel) => panel.link);
  const now = useChat((chat) => chat.now);
  const [typed, setTyped] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [why, setWhy] = useState("");
  useEffect(() => { if (link === "open") void readChat(); }, [link]);
  useKeepPage(busy || (typed !== null && now?.setup === "ready" && typed !== String(now.month.limit)));
  if (!now) return null;
  if (now.setup !== "ready") {
    return <Panel title={words.title}><p>{text.chat.setup[now.setup].title}. {text.chat.setup[now.setup].text}</p><div className={css.note}><code>{text.chat.setup.command}</code></div></Panel>;
  }
  const { month } = now, limit = typed ?? String(month.limit), usd = /^\d+(\.\d{1,2})?$/.test(limit.trim()) ? Number(limit) : NaN;
  const right = usd >= LEAST && usd <= MOST, off = !operator || busy;
  async function change(values: Parameters<typeof changeChat>[0]) {
    setBusy(true);
    const refused = await changeChat(values);
    setWhy(refused && words.notSaved(refused));
    if (!refused && "monthly_usd" in values) setTyped(null);
    setBusy(false);
  }
  return (
    <Panel title={words.title}>
      <p>{words.note}</p>
      <Field label={words.model}><select value={now.model} disabled={off} onChange={({ target }) => void change({ model: target.value })}>
        {now.models.map((model) => <option key={model} value={model}>{words.models[model] ?? model}</option>)}</select></Field>
      <form onSubmit={(event) => { event.preventDefault(); if (right && !off) void change({ monthly_usd: usd }); }}>
        <Field label={words.limit} unit="$" error={right ? undefined : words.bad}><input type="text" inputMode="decimal" value={limit} disabled={off} onChange={({ target }) => setTyped(target.value)} /></Field>
        <p className={css.hint}>{words.limitHint(month.used, month.prices_as_of)}</p>
        <div className={css.save}><Button type="submit" variant={right && usd !== month.limit && !off ? "primary" : "default"} disabled={off || !right || usd === month.limit}>{words.save}</Button></div>
      </form>
      <label className={css.check}><input type="checkbox" checked={now.pictures} disabled={off || now.turn !== null} onChange={({ target }) => void change({ pictures: target.checked })} />
        <span>{words.pictures}<small>{words.picturesHint}</small></span></label>
      {why && <p role="alert" className={css.bad}>{why}</p>}
    </Panel>
  );
}
