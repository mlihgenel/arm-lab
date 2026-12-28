import { Square } from "lucide-react";
import { stopChat, useChat } from "../state/chat";
import { text } from "../text/en";
import { Button } from "../ui";

const words = text.chat;

/** Whether the assistant does something that can be stopped, whoever asked for it and in which chat.
 * Not at once: Stop stands where Send was, and the second press of a double click must not hit it. */
export const useGoes = () => useChat(({ now, sending, justSent }) => !justSent && Boolean(now?.turn || sending));
export function StopChat({ label }: { label?: string }) {
  const stopping = useChat(({ now }) => Boolean(now?.turn?.stopping));
  return <Button icon={Square} aria-label={stopping ? undefined : label} disabled={stopping} onClick={() => void stopChat()}>{stopping ? words.stopping : words.stop}</Button>;
}
