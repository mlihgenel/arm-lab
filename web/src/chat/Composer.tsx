import { ArrowUp, X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, type KeyboardEvent } from "react";
import { ask, newChat, takesKeyboard, useChat } from "../state/chat";
import { useSession, useStatus } from "../state/panel";
import { text } from "../text/en";
import { Button } from "../ui";
import css from "./Chat.module.css";
import { toAboutPayload, type ScreenAbout } from "./screenAbout";
import { StopChat, useGoes } from "./StopChat";

const words = text.chat;
const FRESH = ["updated", "long"]; // this chat takes no more messages

/** Where the person writes, under both tabs. Enter sends; Escape leaves the box, so that Space is the
 * emergency stop again. While the assistant moves the arm, Space in an empty box already is. */
export function Composer({ onAsk, screen }: { onAsk?: () => void; screen?: ScreenAbout }) {
  const { operator } = useSession();
  const { now, draft, sending, refused, aboutDismissed } = useChat();
  const moving = useStatus((status) => Boolean(status.assistant.moving), false);
  const goes = useGoes();
  const box = useRef<HTMLTextAreaElement>(null);
  const dismissed = Boolean(screen && aboutDismissed === screen.key);
  const showAbout = Boolean(screen?.label && !dismissed);
  useLayoutEffect(() => {
    const area = box.current;
    if (!area) return;
    const host = area.closest<HTMLElement>("[data-chat-host]");
    const size = () => {
      const hostH = host?.clientHeight ?? 0;
      const own = area.closest(`.${css.composer}`);
      const fixed = host ? Array.from(host.children).reduce((sum, el) => (el === own || el.querySelector("[role='log']") ? sum : sum + el.getBoundingClientRect().height), 0) : 0;
      const room = Math.max(0, hostH - fixed);
      const min = hostH > 0 && hostH <= 180 ? 36 : 40;
      const cap = hostH > 0 ? Math.max(min, Math.min(160, Math.floor(room * 0.32) - 24)) : 160;
      area.style.height = "auto";
      area.style.height = `${Math.min(area.scrollHeight, cap)}px`;
      area.style.overflowY = area.scrollHeight > cap ? "auto" : "hidden";
    };
    size();
    if (!host || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(size);
    observer.observe(host);
    return () => observer.disconnect();
  }, [draft, showAbout]);
  useEffect(() => { if (box.current && takesKeyboard()) box.current.focus(); });
  if (now?.setup !== "ready") return goes ? <div className={css.composer}><StopChat /></div> : null;
  const { turn, month } = now;
  function send() {
    const message = draft.trim();
    if (!message || sending || !operator) return;
    onAsk?.();
    void ask(message, screen && !dismissed ? toAboutPayload(screen) : undefined);
  }
  function key(event: KeyboardEvent) {
    if (event.key === "Escape") box.current?.blur();
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    send();
  }
  return (
    <div className={css.composer}>
      {refused && <div className={css.refused} role="alert"><span>{refused.why}</span>
        {refused.code === "month" ? <a href="#/settings/assistant">{words.ended.limits}</a> : FRESH.includes(refused.code) && <Button size="s" onClick={() => { const kept = draft; useChat.setState({ draft: "" }); newChat(); useChat.setState({ draft: kept }); }}>{words.newChat}</Button>}</div>}
      {showAbout && screen && (
        <div className={css.about}>
          <span><span className={css.aboutLabel}>{words.aboutChip.prefix}</span> {screen.label}</span>
          <button type="button" aria-label={words.aboutChip.remove} onClick={() => useChat.setState({ aboutDismissed: screen.key })}>
            <X size={12} strokeWidth={1.8} aria-hidden />
          </button>
        </div>
      )}
      <div className={css.box}>
        <textarea ref={box} aria-label={words.message} rows={1} value={draft} disabled={!operator} data-space-stops={moving || undefined}
          placeholder={turn ? words.next : words.placeholder} onChange={({ target }) => useChat.setState({ draft: target.value })} onKeyDown={key} />
        {goes ? <StopChat />
          : <Button icon={ArrowUp} variant="primary" aria-label={words.send} className={css.send} busy={Boolean(sending || turn)} disabled={!operator || !draft.trim()} onClick={send} />}
      </div>
      <p className={css.foot}><span>{moving && draft ? words.spaceTypes : words.onlySim}</span><span>{(turn ? words.atMost : words.spent)(month.used, month.limit)}</span></p>
    </div>
  );
}
