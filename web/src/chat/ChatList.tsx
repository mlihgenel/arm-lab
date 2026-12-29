import { Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { listChats, openChat, removeChat, useChat, type ChatRow } from "../state/chat";
import { formatDay } from "../state/datasetRules";
import { useSession } from "../state/panel";
import { text } from "../text/en";
import { Button, Dialog } from "../ui";
import css from "./Chat.module.css";

const words = text.chat.list;

/** A chat that an experiment began has the words of the agent as its first message, cut short. */
const titled = (title: string) => (title.startsWith("[arm-lab: something happened in experiment ") ? text.experiments.chat.title : title);

export function ChatList({ onClose }: { onClose: () => void }) {
  const { operator } = useSession();
  const open = useChat(({ chat }) => chat);
  const [rows, setRows] = useState<ChatRow[] | null>(null);
  const [why, setWhy] = useState("");
  const [asked, setAsked] = useState<ChatRow | null>(null);
  useEffect(() => {
    let on = true;
    listChats().then((found) => { if (on) setRows(found); }, () => { if (on) setWhy(words.failed); });
    return () => { on = false; };
  }, []);
  async function remove({ id }: ChatRow) {
    const refused = await removeChat(id);
    setAsked(null);
    setWhy(refused);
    if (!refused) setRows((before) => before?.filter((row) => row.id !== id) ?? null);
  }
  if (asked) {
    return <Dialog title={words.sure} onClose={() => setAsked(null)} actions={<><Button onClick={() => setAsked(null)}>{words.cancel}</Button><Button variant="danger" onClick={() => void remove(asked)}>{words.yes}</Button></>}>
      <p>{titled(asked.title)}</p><p className={css.quiet}>{words.gone}</p></Dialog>;
  }
  return (
    <Dialog title={words.title} onClose={onClose}>
      {why && <p className={css.bad} role="alert">{why}</p>}
      {!rows && !why && <p className={css.quiet} role="status">{text.chat.reading}</p>}
      {rows?.length === 0 && <p className={css.quiet}>{words.empty}</p>}
      <ul className={css.chats}>{rows?.map((row) => (
        <li key={row.id}>
          <button type="button" aria-current={row.id === open || undefined} onClick={() => { void openChat(row.id); onClose(); }}>{titled(row.title)}<span className={css.quiet}>{formatDay(new Date(row.at * 1000).toISOString())}</span></button>
          <Button size="s" variant="quiet" icon={Trash2} className={css.icon} aria-label={words.remove(titled(row.title))} disabled={!operator} onClick={() => setAsked(row)} />
        </li>))}</ul>
    </Dialog>
  );
}
