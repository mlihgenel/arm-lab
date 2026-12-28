import { MessageSquare } from "lucide-react";
import { go, useRoute } from "../routes";
import { askAbout } from "../state/chat";
import { setPrefs, usePrefs } from "../state/prefs";
import { text } from "../text/en";
import { Button } from "../ui";

const WITH_ARM = ["operate", "record", "run"]; // these pages have the assistant beside the arm

/** Opens a new chat with a question about what is shown. The person reads it before it is sent. */
export function AskAbout({ message }: { message: string }) {
  const { page } = useRoute();
  const ready = usePrefs((prefs) => prefs.assistant);
  if (!ready) return null;
  function press() {
    const to = WITH_ARM.includes(page) ? page : "operate";
    askAbout(message);
    setPrefs({ side: { ...usePrefs.getState().side, [to]: "assistant" } });
    if (to !== page) go(to);
  }
  return <Button size="s" icon={MessageSquare} onClick={press}>{text.chat.about.ask}</Button>;
}
