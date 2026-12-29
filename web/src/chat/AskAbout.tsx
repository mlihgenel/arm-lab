import { MessageSquare } from "lucide-react";
import { go, useRoute } from "../routes";
import { useWidth } from "../shell/useWidth";
import { askAbout } from "../state/chat";
import { setPrefs, usePrefs } from "../state/prefs";
import { text } from "../text/en";
import { Button } from "../ui";
import { openAssistantWindow, useAssistantUi } from "./assistantUi";

const WITH_ARM = ["operate", "record", "run"]; // these pages have the assistant beside the arm

/** Opens a new chat with a question about what is shown. The person reads it before it is sent. */
export function AskAbout({ message }: { message: string }) {
  const { page } = useRoute();
  const wide = useWidth(900);
  const ready = usePrefs((prefs) => prefs.assistant);
  if (!ready) return null;
  function press() {
    askAbout(message);
    if (!wide || usePrefs.getState().assistantForm !== "dock") {
      openAssistantWindow();
      return;
    }
    const to = WITH_ARM.includes(page) ? page : "operate";
    setPrefs({ side: { ...usePrefs.getState().side, [to]: "assistant" } });
    useAssistantUi.setState(({ revealSide }) => ({ revealSide: revealSide + 1 }));
    if (to !== page) go(to);
  }
  return <Button size="s" icon={MessageSquare} onClick={press}>{text.chat.about.ask}</Button>;
}
