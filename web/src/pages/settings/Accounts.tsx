import { useState } from "react";
import { useKeepPage } from "../../chat/panelOpen";
import { cancelSignIn, loadAccount, signIn, signingIn, signOut, useHub, useReadHub } from "../../state/hub";
import { text } from "../../text/en";
import { Button, Dialog, Panel, StatusDot } from "../../ui";
import css from "./Settings.module.css";

const words = text.settings.hub;
const clock = (seconds: number) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

function Code({ code, url, left, host }: { code: string; url: string; left: number | null; host: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => { try { await navigator.clipboard.writeText(code); setCopied(true); } catch { /* it can be read and typed */ } };
  return (
    <ol className={css.steps}>
      <li>{words.steps.open}<br /><a className={css.button} href={url} target="_blank" rel="noopener noreferrer">{words.open}</a></li>
      <li>{words.steps.code}<div className={css.row}><strong className={css.code}>{code}</strong><Button size="s" onClick={() => void copy()}>{copied ? words.copied : words.copy}</Button></div></li>
      <li>{words.steps.approve(host)} {left !== null && <span className={css.hint}>{words.left(clock(left))}</span>}</li>
    </ol>
  );
}

export function Accounts({ operator }: { operator: boolean }) {
  useReadHub();
  const { account, failed, checking, login, sending, error, user } = useHub();
  const [asking, setAsking] = useState<"in" | "out" | null>(null);
  const host = account?.computer ?? words.thisComputer, who = account?.user ?? words.saved;
  const waits = signingIn(login), saved = account?.token_source === "saved";
  useKeepPage(waits || sending !== null || Boolean(operator && login?.user_code && login.url));
  const free = operator && login !== null && !sending && !waits;
  const why = !login ? "" : !operator ? (waits ? words.elsewhere : text.why.control) : login.sign_in_problem || (account?.token_source && login.sign_out_problem) || "";
  const ended = login?.state === "done" ? (user && words.done(user)) : words.ends[login?.state ?? ""] ?? (login?.state === "failed" ? login.error : "");
  return (
    <Panel title={words.title} actions={<Button size="s" disabled={checking} onClick={() => void loadAccount(true)}>{checking ? words.checking : words.check}</Button>}>
      {failed ? <p role="alert" className={css.bad}>{words.states.unreachable}</p> : account && <>
        <StatusDot tone={account.state === "signed_in" ? "ok" : account.state === "no_login" ? "off" : "warn"} label={words.states[account.state] ?? account.state} />
        {account.user && <p><strong>{account.user}</strong>{account.token_source && ` (${words.sources[account.token_source] ?? account.token_source})`}</p>}
        {account.orgs.length > 0 && <p className={css.hint}>{`${words.orgs}: ${account.orgs.join(", ")}`}</p>}
      </>}
      {ended && !sending && <p role="status" className={login?.state === "done" ? css.good : css.bad}>{ended}</p>}
      {error && <p role="alert" className={css.bad}>{error}</p>}
      {(sending === "in" || login?.state === "starting") && <p role="status">{words.asking}</p>}
      {login?.state === "saving" && <p role="status">{words.saving}</p>}
      {operator && login?.user_code && login.url && <Code key={login.user_code} code={login.user_code} url={login.url} left={login.expires_in} host={host} />}
      <div className={css.save}>
        {waits ? operator && login?.state !== "saving" && <Button disabled={sending !== null} onClick={() => void cancelSignIn()}>{words.cancel}</Button> : <>
          {!login?.sign_in_problem && <Button variant={free && account?.state !== "signed_in" ? "primary" : "default"} disabled={!free} onClick={() => (saved ? setAsking("in") : void signIn())}>
            {account?.state === "signed_in" ? words.other : saved ? words.again : words.signIn}</Button>}
          {saved && !login?.sign_out_problem && <Button variant="quiet" disabled={!free} onClick={() => setAsking("out")}>{words.signOut}</Button>}</>}
        {why && <p className={css.hint}>{why}</p>}
      </div>
      {!login?.sign_in_problem && <p className={css.hint}>{words.note(host)}</p>}
      {asking && (
        <Dialog title={asking === "in" ? words.inTitle : words.outTitle} onClose={() => setAsking(null)} actions={<><Button onClick={() => setAsking(null)}>{words.cancel}</Button>
          <Button variant={asking === "in" ? "primary" : "danger"} disabled={!free} onClick={() => { void (asking === "in" ? signIn : signOut)(); setAsking(null); }}>{asking === "in" ? words.go : words.signOut}</Button></>}>
          <p>{asking === "in" ? words.inText(who, host) : words.outText(who, host)}</p>
        </Dialog>
      )}
    </Panel>
  );
}
