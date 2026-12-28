import { useEffect, useState } from "react";
import type { Page } from "../routes";
import { shownTurns, useChat } from "../state/chat";
import { setPrefs, usePrefs } from "../state/prefs";
import { AssistantBubble } from "./AssistantBubble";
import { AssistantWindow } from "./AssistantWindow";

function latestReply(state: Pick<ReturnType<typeof useChat.getState>, "kept" | "live" | "chat">) {
  const turns = shownTurns(state);
  for (let i = turns.length - 1; i >= 0; i--) {
    const turn = turns[i]!;
    for (let j = turn.items.length - 1; j >= 0; j--) {
      const item = turn.items[j]!;
      if (item.kind === "text" && item.text.trim()) {
        return { key: `${state.chat ?? ""}:${turn.id}:${j}:${item.text.length}`, text: item.text };
      }
    }
  }
  return { key: "", text: "" };
}

/** Lives at App level so the assistant stays open across every page without mounting a second Composer. */
export function AssistantHost({ page, wide }: { page: Page; wide: boolean }) {
  const form = usePrefs((prefs) => prefs.assistantForm);
  const known = usePrefs((prefs) => prefs.assistant);
  const setup = useChat((chat) => chat.now?.setup);
  const chat = useChat((state) => state.chat);
  const kept = useChat((state) => state.kept);
  const live = useChat((state) => state.live);

  useEffect(() => {
    if (setup && (setup === "ready") !== known) setPrefs({ assistant: setup === "ready" });
  }, [setup, known]);

  const showWindow = form === "window";
  const showBubble = wide ? form === "bubble" : form !== "window";
  const reply = latestReply({ chat, kept, live });

  const [seen, setSeen] = useState(() => ({ bubble: showBubble, key: reply.key }));
  if (!showBubble && (seen.bubble || seen.key !== reply.key)) {
    setSeen({ bubble: false, key: reply.key });
  } else if (showBubble && !seen.bubble) {
    setSeen({ bubble: true, key: reply.key });
  }
  const unread = showBubble && seen.bubble && reply.key && reply.key !== seen.key ? reply.text : "";

  if (showWindow) return <AssistantWindow page={page} narrow={!wide} />;
  if (showBubble) return <AssistantBubble page={page} narrow={!wide} unread={unread} />;
  return null;
}
