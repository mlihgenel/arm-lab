import { History, MessageSquare, PanelRight, PictureInPicture2, Plus } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode, type Ref } from "react";
import { newChat, useChat } from "../state/chat";
import { setPrefs, usePrefs } from "../state/prefs";
import { text } from "../text/en";
import { Button } from "../ui";
import { Assistant } from "./Assistant";
import { openAssistantWindow } from "./assistantUi";
import css from "./Chat.module.css";
import { ChatList } from "./ChatList";
import { Composer } from "./Composer";
import { useScreenAbout } from "./screenAbout";
import { StopChat, useGoes } from "./StopChat";
import { useWaits } from "./Turn";

const words = text.chat;
const TABS = ["assistant", "controls"] as const;
type Tab = (typeof TABS)[number];

export interface SideParts { box: Ref<HTMLDivElement>; open: boolean; floats: boolean; show: () => void; hide: () => void }
interface Props extends SideParts { page: string; asks: string; controls: ReactNode }

/** The right side of the working pages: the assistant or the controls, and where the person writes. */
export function Side({ box, open, floats, show, hide, page, asks, controls }: Props) {
  const setup = useChat((chat) => chat.now?.setup);
  const chosen = usePrefs((prefs) => prefs.side[page]), known = usePrefs((prefs) => prefs.assistant);
  const form = usePrefs((prefs) => prefs.assistantForm);
  const docked = floats && form === "dock";
  const ready = setup ? setup === "ready" : known;
  const waits = useWaits(), goes = useGoes();
  const screen = useScreenAbout();
  const [seen, setSeen] = useState(""); // the question for which another tab was chosen
  const [list, setList] = useState(false);
  const own = useRef<HTMLDivElement>(null), write = useRef(false);
  const tab: Tab = asks && seen !== asks ? "controls" : chosen ?? (page === "operate" && ready ? "assistant" : "controls");
  useEffect(() => { if (setup && (setup === "ready") !== known) setPrefs({ assistant: setup === "ready" }); }, [setup, known]);
  useEffect(() => { if (open && docked && write.current) { write.current = false; own.current?.querySelector("textarea")?.focus(); } }, [open, docked]);

  function choose(next: Tab) {
    setSeen(asks);
    setPrefs({ side: { ...usePrefs.getState().side, [page]: next } });
  }
  function move(event: KeyboardEvent) {
    if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return;
    const next = tab === "assistant" ? "controls" : "assistant";
    choose(next);
    own.current?.querySelector<HTMLElement>(`[data-tab="${next}"]`)?.focus();
  }
  if (!docked) {
    if (!open) return <Button size="s" icon={PanelRight} aria-expanded={false} onClick={show}>{words.show}</Button>;
    return (
      <div ref={box} role="group" aria-label={text.stage.side} className={css.side} data-floating={floats || undefined} data-chat-host="">
        <div ref={own} className={css.inside}>
          {floats && (
            <header className={css.head}>
              <h2 className={css.sideTitle}>{words.tabs.controls}</h2>
              <Button size="s" variant="quiet" icon={PanelRight} className={css.hide} aria-expanded aria-label={text.stage.hide} onClick={hide}>{words.hide}</Button>
            </header>
          )}
          <div className={css.controls}>{controls}</div>
        </div>
      </div>
    );
  }
  if (!open) {
    return <>
      <Button size="s" icon={PanelRight} aria-expanded={false} onClick={show}>{words.show}</Button>
      {(ready || goes) && <div className={css.line}>{ready && <button type="button" className={css.quick} onClick={() => { write.current = true; choose("assistant"); show(); }}>
        <MessageSquare size={18} strokeWidth={1.8} aria-hidden />{waits ? <em>{words.waits}</em> : words.placeholder}</button>}{goes && <StopChat label={words.stopIt} />}</div>}
    </>;
  }
  return (
    <div ref={box} role="group" aria-label={text.stage.side} className={css.side} data-floating={floats || undefined} data-chat-host="">
      <div ref={own} className={css.inside}>
        <header className={css.head}>
          <div role="tablist" aria-label={words.tabs.label} className={css.tabs} onKeyDown={move}>
            {TABS.map((one) => <button key={one} type="button" role="tab" data-tab={one} aria-selected={one === tab} aria-controls={`side-${one}`} tabIndex={one === tab ? 0 : -1} onClick={() => choose(one)}>
              {words.tabs[one]}{one === "assistant" && waits && tab !== one && <span className={css.dot}><span className="visually-hidden">{words.waits}</span></span>}</button>)}
          </div>
          {tab === "assistant" && <>
            <Button size="s" variant="quiet" icon={Plus} className={css.icon} aria-label={words.newChat} title={words.newChat} onClick={newChat} />
            <Button size="s" variant="quiet" icon={History} className={css.icon} aria-label={words.earlier} title={words.earlier} onClick={() => setList(true)} /></>}
          <Button size="s" variant="quiet" icon={PictureInPicture2} className={css.icon} aria-label={words.window.open} title={words.window.open} onClick={openAssistantWindow} />
          {floats && <Button size="s" variant="quiet" icon={PanelRight} className={css.hide} aria-expanded aria-label={text.stage.hide} onClick={hide}>{words.hide}</Button>}
        </header>
        <div role="tabpanel" id={`side-${tab}`} aria-label={words.tabs[tab]} className={tab === "controls" ? css.controls : css.chat}>
          {tab === "controls" ? controls : <Assistant screen={screen} />}
        </div>
        <Composer screen={screen} onAsk={() => { if (tab !== "assistant") choose("assistant"); }} />
      </div>
      {list && <ChatList onClose={() => setList(false)} />}
    </div>
  );
}
