import { FlaskConical, Square } from "lucide-react";
import { useState } from "react";
import { experimentOf } from "../state/chat";
import { changeExperiment, useExperiments, useWatchExperiment } from "../state/experiments";
import { useSession } from "../state/panel";
import { text } from "../text/en";
import { Button, Dialog } from "../ui";
import css from "./Chat.module.css";

const words = text.experiments;
const link = (id: string) => `#/training/experiments/${encodeURIComponent(id)}`;

/** What woke the assistant: nobody wrote it, so it does not look like a message. */
export function Woken({ message }: { message: string }) {
  const { id, told } = experimentOf(message)!;
  return <p className={css.woken}><FlaskConical size={16} strokeWidth={1.8} aria-hidden /><span>{words.chat.woken(told)}</span><a href={link(id)}>{words.openIt}</a></p>;
}

/** Ends it for good, after a question. */
export function EndExperiment({ id }: { id: string }) {
  const { operator } = useSession();
  const doing = useExperiments((all) => all.doing);
  const [asks, setAsks] = useState(false);
  return <>
    <Button size="s" icon={Square} busy={doing === "end"} disabled={Boolean(doing)} why={operator ? undefined : text.why.control} tucked onClick={() => setAsks(true)}>{words.end}</Button>
    {asks && <Dialog title={words.endAsk} onClose={() => setAsks(false)} actions={<><Button onClick={() => setAsks(false)}>{words.keep}</Button>
      <Button variant="danger" onClick={() => { setAsks(false); void changeExperiment(id, "end"); }}>{words.end}</Button></>}><p>{words.endNote}</p></Dialog>}
  </>;
}

/** The experiment of this chat, while it is paused: a person lets it go on or ends it. */
export function PausedExperiment({ id }: { id: string }) {
  useWatchExperiment(id);
  const { operator } = useSession();
  const one = useExperiments(({ known }) => known[id]), doing = useExperiments((all) => all.doing), why = useExperiments((all) => all.why[id]);
  const [title, note] = (one?.state === "paused" && words.paused[one.paused ?? ""]) || [];
  if (!title) return null;
  return (
    <div role="group" aria-label={title} className={css.card} data-open>
      <span className={css.kind}>{text.chat.card.kinds.experiment}<em>{words.states.paused}</em></span>
      <strong>{title}</strong><p className={css.quiet}>{note}</p>
      <div className={css.buttons}>
        <Button size="s" variant="primary" busy={doing === "go_on"} disabled={Boolean(doing)} why={operator ? undefined : text.why.control} tucked onClick={() => void changeExperiment(id, "go_on")}>{words.goOn}</Button>
        <a className={css.other} href={link(id)}>{words.open}</a>
        <EndExperiment id={id} />
      </div>
      {why && <p className={css.bad} role="alert">{why}</p>}
    </div>
  );
}
