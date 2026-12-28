import { Square } from "lucide-react";
import { useEffect, useState } from "react";
import { stopChat, useChat } from "../state/chat";
import { text } from "../text/en";
import { Button } from "../ui";

const words = text.chat;
const TWICE_MS = 500; // Stop stands where Send was: the second press of a double click must not hit it

/** Whether the assistant does something that can be stopped, whoever asked for it and in which chat. */
export function useGoes(): boolean {
  const turn = useChat(({ now }) => Boolean(now?.turn)), sending = useChat((chat) => Boolean(chat.sending));
  const [late, setLate] = useState(false);
  useEffect(() => {
    if (!sending) return;
    const timer = setTimeout(() => setLate(true), TWICE_MS);
    return () => { clearTimeout(timer); setLate(false); };
  }, [sending]);
  return turn || (sending && late);
}
export function StopChat({ label }: { label?: string }) {
  const stopping = useChat(({ now }) => Boolean(now?.turn?.stopping));
  return <Button icon={Square} aria-label={stopping ? undefined : label} disabled={stopping} onClick={() => void stopChat()}>{stopping ? words.stopping : words.stop}</Button>;
}
