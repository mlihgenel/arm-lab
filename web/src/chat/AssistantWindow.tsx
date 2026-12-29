import { GripVertical, History, Minus, Plus, X } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { STAGE_PAGES, type Page } from "../routes";
import { useViewport } from "../shell/useWidth";
import { LivePicture } from "../stage/CameraView";
import { useStatus } from "../state/panel";
import { newChat } from "../state/chat";
import { setPrefs, usePrefs, type WindowRect } from "../state/prefs";
import { text } from "../text/en";
import { Button } from "../ui";
import { Assistant } from "./Assistant";
import { dockAssistant, shrinkAssistant, useAssistantUi } from "./assistantUi";
import { ChatList } from "./ChatList";
import { Composer } from "./Composer";
import { useScreenAbout } from "./screenAbout";
import { clampWindow, defaultWindow } from "./windowGeometry";
import css from "./Window.module.css";

const words = text.chat;
const STEP_PX = 24;

function ScenePreview({ compact = false }: { compact?: boolean }) {
  const showing = useStatus((status) => status.sim && status.state !== "DISCONNECTED" && Boolean(status.sim_scene_undo || status.assistant.moving), false);
  const camera = useStatus((status) => Object.keys(status.cameras).find((name) => status.cameras[name]?.primary) ?? Object.keys(status.cameras)[0], undefined);
  if (!showing || !camera) return null;
  return <div className={css.scenePreview} data-compact={compact || undefined}>
    {!compact && <div className={css.scenePicture}><LivePicture name={camera} large={false} /></div>}
    <a href="#/operate">{text.sim.watchOnOperate}</a>
  </div>;
}

/** Floating desktop assistant window (>= 900 px) and mobile bottom sheet (< 900 px). */
export function AssistantWindow({ page, narrow }: { page: Page; narrow: boolean }) {
  const stage = STAGE_PAGES.includes(page);
  const viewport = useViewport();
  const screen = useScreenAbout();
  const saved = usePrefs((prefs) => prefs.assistantWindow);
  const dockHeight = useAssistantUi((ui) => ui.dockHeight);
  const focusTarget = useAssistantUi((ui) => ui.focusTarget);
  const [list, setList] = useState(false);
  const [liveRect, setLiveRect] = useState<WindowRect | null>(null);
  const drag = useRef<{ kind: "move" | "size"; pointerId: number; px: number; py: number; rect: WindowRect } | null>(null);
  const barRef = useRef<HTMLDivElement>(null);
  const sheetHeadRef = useRef<HTMLElement>(null);

  useEffect(() => {
    if (narrow && drag.current) {
      drag.current = null;
      setLiveRect(null);
    }
  }, [narrow]);

  useEffect(() => {
    if (focusTarget !== "window") return;
    useAssistantUi.setState({ focusTarget: null });
    const target = narrow ? sheetHeadRef.current : barRef.current;
    if (target && document.activeElement?.tagName !== "TEXTAREA") target.focus();
  }, [focusTarget, narrow]);

  if (narrow) {
    return (
      <section role="region" aria-label={words.tabs.assistant} className={`${css.sheet} ${css.come}`} data-sheet="" data-chat-host="">
        <span className={css.pill} aria-hidden="true" />
        <header ref={sheetHeadRef} tabIndex={-1} className={css.sheetHead}>
          <h2>{words.tabs.assistant}</h2>
          <Button size="s" variant="quiet" icon={Plus} className={css.sheetBtn} aria-label={words.newChat} title={words.newChat} onClick={newChat} />
          <Button size="s" variant="quiet" icon={History} className={css.sheetBtn} aria-label={words.earlier} title={words.earlier} onClick={() => setList(true)} />
          <Button size="s" variant="quiet" icon={Minus} className={css.sheetBtn} aria-label={words.window.shrink} title={words.window.shrink} onClick={shrinkAssistant} />
        </header>
        <div className={css.body}><Assistant screen={screen} /></div>
        {!stage && <ScenePreview compact={viewport.h < 640} />}
        <Composer screen={screen} />
        {list && <ChatList onClose={() => setList(false)} />}
      </section>
    );
  }

  const rect = clampWindow(liveRect ?? saved ?? defaultWindow(viewport, stage, dockHeight), viewport, stage, dockHeight);

  function start(event: PointerEvent<HTMLElement>, kind: "move" | "size") {
    if (event.button !== 0 || drag.current) return;
    if (kind === "move" && (event.target as HTMLElement).closest("button")) return;
    drag.current = { kind, pointerId: event.pointerId, px: event.clientX, py: event.clientY, rect };
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* jsdom */ }
  }
  function move(event: PointerEvent<HTMLElement>) {
    const d = drag.current;
    if (!d || d.pointerId !== event.pointerId) return;
    const dx = event.clientX - d.px;
    const dy = event.clientY - d.py;
    const raw = d.kind === "move"
      ? { ...d.rect, x: d.rect.x + dx, y: d.rect.y + dy }
      : { ...d.rect, w: d.rect.w + dx, h: d.rect.h + dy };
    setLiveRect(clampWindow(raw, viewport, stage, dockHeight));
  }
  function cancel(event?: PointerEvent<HTMLElement>) {
    const d = drag.current;
    if (!d) return;
    if (event && event.pointerId !== undefined && d.pointerId !== event.pointerId) return;
    drag.current = null;
    setLiveRect(null);
  }
  function end(event: PointerEvent<HTMLElement>) {
    const d = drag.current;
    if (!d || d.pointerId !== event.pointerId) return;
    drag.current = null;
    try { event.currentTarget.releasePointerCapture(event.pointerId); } catch { /* jsdom */ }
    const dx = event.clientX - d.px;
    const dy = event.clientY - d.py;
    if (dx === 0 && dy === 0) { setLiveRect(null); return; }
    const raw = d.kind === "move"
      ? { ...d.rect, x: d.rect.x + dx, y: d.rect.y + dy }
      : { ...d.rect, w: d.rect.w + dx, h: d.rect.h + dy };
    setLiveRect(null);
    setPrefs({ assistantWindow: clampWindow(raw, viewport, stage, dockHeight) });
  }
  function reset() {
    setLiveRect(null);
    setPrefs({ assistantWindow: null });
  }
  function onBarKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.target !== event.currentTarget) return;
    const step = event.shiftKey ? STEP_PX * 2 : STEP_PX;
    if (event.key === "Home") { event.preventDefault(); reset(); return; }
    const delta = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[event.key];
    if (!delta) return;
    event.preventDefault();
    setPrefs({ assistantWindow: clampWindow({ ...rect, x: rect.x + delta[0]!, y: rect.y + delta[1]! }, viewport, stage, dockHeight) });
  }

  return (
    <section
      role="region"
      aria-label={words.window.label}
      className={`${css.window} ${css.come}`}
      data-chat-host=""
      style={{ left: rect.x, top: rect.y, width: rect.w, height: rect.h }}
    >
      <div
        ref={barRef}
        className={css.bar}
        data-drag-bar
        role="group"
        tabIndex={0}
        aria-label={words.window.move}
        onPointerDown={(event) => start(event, "move")}
        onPointerMove={move}
        onPointerUp={end}
        onPointerCancel={cancel}
        onLostPointerCapture={cancel}
        onDoubleClick={(event) => { if (!(event.target as HTMLElement).closest("button")) reset(); }}
        onKeyDown={onBarKeyDown}
      >
        <span className={css.grip} aria-hidden="true"><GripVertical size={16} strokeWidth={1.8} /></span>
        <h2 className={css.title}>{words.tabs.assistant}</h2>
        <Button size="s" variant="quiet" icon={Plus} className={css.icon} aria-label={words.newChat} title={words.newChat} onClick={newChat} />
        <Button size="s" variant="quiet" icon={History} className={css.icon} aria-label={words.earlier} title={words.earlier} onClick={() => setList(true)} />
        <Button size="s" variant="quiet" icon={Minus} className={css.icon} aria-label={words.window.shrink} title={words.window.shrink} onClick={shrinkAssistant} />
        <Button size="s" variant="quiet" icon={X} className={css.icon} aria-label={words.window.dock} title={words.window.dock} onClick={() => dockAssistant(page)} />
      </div>
      <div className={css.body}><Assistant screen={screen} /></div>
      {!stage && <ScenePreview compact={rect.h < 340} />}
      <Composer screen={screen} />
      <span
        className={css.resize}
        aria-hidden="true"
        onPointerDown={(event) => start(event, "size")}
        onPointerMove={move}
        onPointerUp={end}
        onPointerCancel={cancel}
        onLostPointerCapture={cancel}
      />
      {list && <ChatList onClose={() => setList(false)} />}
    </section>
  );
}
