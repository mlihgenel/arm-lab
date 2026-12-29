import { useState } from "react";
import { useKeepPage } from "../../chat/panelOpen";
import { deleteKey, makeKey, useAssistantList, type Access, type AppKey } from "../../state/assistant";
import { useStatus } from "../../state/panel";
import { text } from "../../text/en";
import { Button, Dialog, Field, Panel, Segmented } from "../../ui";
import { PanelAssistant } from "./PanelAssistant";
import css from "./Settings.module.css";

const words = text.settings.assistant;
/** The bridge of this version. What is between two versions has no tag: then the newest. */
const from = (version: string) =>
  `git+https://github.com/mlihgenel/arm-lab${/^\d+\.\d+\.\d+$/.test(version) ? `@v${version}` : ""}#subdirectory=mcp-bridge`;

function Connection({ secret, hide }: { secret: string; hide: () => void }) {
  const [app, choose] = useState<"claude" | "codex" | "desktop">("claude");
  const [feedback, setFeedback] = useState("");
  const source = from(useStatus((status) => status.versions?.agent ?? "", ""));
  const launch = `uvx --from "${source}" arm-lab-mcp`;
  const env = { ARMLAB_KEY: secret, ARMLAB_URL: location.origin };
  const recipe = {
    claude: `claude mcp add arm-lab --scope user -e ARMLAB_KEY=${secret} -e ARMLAB_URL=${location.origin} -- ${launch}`,
    codex: `codex mcp add arm-lab --env ARMLAB_KEY=${secret} --env ARMLAB_URL=${location.origin} -- ${launch}`,
    desktop: JSON.stringify({ mcpServers: { "arm-lab": { command: "uvx", args: ["--from", source, "arm-lab-mcp"], env } } }, null, 2),
  }[app];
  async function copy() {
    try { await navigator.clipboard.writeText(recipe); setFeedback(words.copied); }
    catch { setFeedback(words.manual); }
  }
  return <div className={css.group}>
    <p role="status"><strong>{words.once}</strong></p>
    <Segmented label={words.app} value={app} onChange={next => { choose(next); setFeedback(""); }}
      options={[{ value: "claude", label: words.claude }, { value: "codex", label: words.codex }, { value: "desktop", label: words.desktop }]} />
    <p className={css.hint}>{app === "desktop" ? words.config : words.terminal}</p>
    <div className={css.note}><code className={css.path} style={{ whiteSpace: "pre-wrap" }}>{recipe}</code></div>
    {app === "codex" && <p className={css.hint}>{words.patience}</p>}
    <div className={css.row}>
      <Button variant="primary" onClick={() => void copy()}>{words.copy}</Button>
      <Button onClick={hide}>{words.done}</Button>
      <span role="status" className={css.hint}>{feedback}</span>
    </div>
  </div>;
}

export function Assistant({ operator }: { operator: boolean }) {
  const { rows, failed, reload } = useAssistantList("keys");
  const [name, setName] = useState("");
  const [access, setAccess] = useState<Access>("look");
  const [pictures, setPictures] = useState(false);
  const [made, setMade] = useState<{ id: string; key: string } | null>(null);
  const [asking, setAsking] = useState<AppKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const disabled = !operator || busy;
  useKeepPage(Boolean(name || access !== "look" || pictures || busy || (made && operator)));
  async function change(remove?: AppKey) {
    if (disabled) return;
    setBusy(true); setError(""); setAsking(null);
    try {
      if (remove) {
        await deleteKey(remove.id);
        if (made?.id === remove.id) setMade(null);
      } else {
        setMade(await makeKey(name.trim(), access, pictures));
        setName(""); setAccess("look"); setPictures(false);
      }
    } catch (err) { setError((err as Error).message); }
    finally { setBusy(false); reload(); }
  }
  return <>
    <PanelAssistant />
    <Panel title={words.title}>
      <p>{words.reads}</p>
      <p className={css.hint}>{words.stop}</p>
      {made && operator ? <Connection secret={made.key} hide={() => setMade(null)} /> :
        <form className={css.fields} onSubmit={event => { event.preventDefault(); if (name.trim()) void change(); }}>
          <Field label={words.name}><input disabled={disabled} maxLength={40} value={name} onChange={event => setName(event.target.value)} /></Field>
          <div className={css.group}>
            <h3>{words.access}</h3>
            <Segmented label={words.access} disabled={disabled} value={access} onChange={setAccess}
              options={[{ value: "look", label: words.look }, { value: "act", label: words.act }]} />
            {access === "act" && <p className={css.hint}>{words.acts}</p>}
          </div>
          <label className={css.check}>
            <input type="checkbox" checked={pictures} disabled={disabled} onChange={event => setPictures(event.target.checked)} />
            <span>{words.pictures}<small>{words.picturesHint}</small></span>
          </label>
          <div className={css.save}>
            <Button type="submit" variant="primary" disabled={disabled || !name.trim()}>{words.make}</Button>
            {!operator && <p className={css.hint}>{text.why.control}</p>}
          </div>
        </form>}
      {error && <p role="alert" className={css.bad}>{error}</p>}
    </Panel>
    <Panel title={words.keys} actions={<a href="#/activity/assistant">{words.calls}</a>}>
      {failed ? <p role="alert" className={css.bad}>{words.failed} <Button size="s" onClick={reload}>{text.settings.tryAgain}</Button></p> :
        !rows ? <p role="status">{text.settings.loading}</p> :
        !rows.length ? <p className={css.hint}>{words.empty}</p> :
        <ul className={css.list}>{rows.map(row => <li key={row.id}>
          <span><strong>{row.name}</strong> · {words[row.access]}{row.pictures && ` · ${words.seesPictures}`}<br />
            <span className={css.hint}>{row.last_used === null ? words.never : words.last(new Date(row.last_used * 1000).toLocaleString())}</span>
          </span>
          <Button size="s" disabled={disabled} onClick={() => setAsking(row)}>{words.remove}</Button>
        </li>)}</ul>}
    </Panel>
    {asking && <Dialog title={words.confirm(asking.name)} onClose={() => setAsking(null)} actions={<>
      <Button onClick={() => setAsking(null)}>{text.settings.cancel}</Button>
      <Button variant="danger" disabled={disabled} onClick={() => void change(asking)}>{words.remove}</Button>
    </>}><p>{words.revoke}</p></Dialog>}
  </>;
}
