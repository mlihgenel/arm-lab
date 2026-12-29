import { GripVertical, History, Minus, Plus, X } from "lucide-react";
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { STAGE_PAGES, type Page } from "../routes";
import { LivePicture } from "../stage/CameraView";
import { useStatus } from "../state/panel";
import { newChat } from "../state/chat";
import { setPrefs, usePrefs, type WindowRect } from "../state/prefs";
import { text } from "../text/en";
import { Button } from "../ui";
import { Assistant } from "./Assistant";
import { dockAssistant, shrinkAssistant } from "./assistantUi";
import { ChatList } from "./ChatList";
import { Composer } from "./Composer";
import { clampWindow, defaultWindow, type Viewport } from "./windowGeometry";
import css from "./Window.module.css";

const words = text.chat;
const STEP_PX = 24;

function useViewport(): Viewport {
  const [size, setSize] = useState<Viewport>(() => ({ w: window.innerWidth, h: window.innerHeight }));
  useEffect(() => {
    const onResize = () => setSize({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return size;
}

function ScenePreview() {
  const showing = useStatus((status) => status.sim && status.state !== "DISCONNECTED" && Boolean(status.sim_scene_undo || status.assistant.moving), false);
  const camera = useStatus((status) => Object.keys(status.cameras).find((name) => status.cameras[name]?.primary) ?? Object.keys(status.cameras)[0], undefined);
  if (!showing || !camera) return null;
  return <div className={css.scenePreview}>
    <div className={css.scenePicture}><LivePicture name={camera} large={false} /></div>
    <a href="#/operate">{text.sim.watchOnOperate}</a>
  </div>;
}

/** Floating desktop assistant window (>= 900 px) and mobile bottom sheet (< 900 px). */
export function AssistantWindow({ page, narrow }: { page: Page; narrow: boolean }) {
  const stage = STAGE_PAGES.includes(page);
  const viewport = useViewport();
  const saved = usePrefs((prefs) => prefs.assistantWindow);
  const [list, setList] = useState(false);
  const [liveRect, setLiveRect] = useState<WindowRect | null>(null);
  const drag = useRef<{ kind: "move" | "size"; px: number; py: number; rect: WindowRect } | null>(null);

  if (narrow) {
    return (
      <section role="region" aria-label={words.tabs.assistant} className={`${css.sheet} ${css.come}`}>
        <span className={css.pill} aria-hidden="true" />
        <header className={css.sheetHead}>
          <h2>{words.tabs.assistant}</h2>
          <Button size="s" variant="quiet" icon={Plus} className={css.sheetBtn} aria-label={words.newChat} title={words.newChat} onClick={newChat} />
          <Button size="s" variant="quiet" icon={History} className={css.sheetBtn} aria-label={words.earlier} title={words.earlier} onClick={() => setList(true)} />
          <Button size="s" variant="quiet" icon={Minus} className={css.sheetBtn} aria-label={words.window.shrink} title={words.window.shrink} onClick={shrinkAssistant} />
        </header>
        <div className={css.body}><Assistant /></div>
        {!stage && <ScenePreview />}
        <Composer />
        {list && <ChatList onClose={() => setList(false)} />}
      </section>
    );
  }

  const rect = liveRect ?? (saved ? clampWindow(saved, viewport, stage) : defaultWindow(viewport, stage));

  function start(event: PointerEvent<HTMLElement>, kind: "move" | "size") {
    if (event.button !== 0) return;
    if (kind === "move" && (event.target as HTMLElement).closest("button")) return;
    drag.current = { kind, px: event.clientX, py: event.clientY, rect };
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* jsdom */ }
  }
  function move(event: PointerEvent<HTMLElement>) {
    const d = drag.current;
    if (!d) return;
    const dx = event.clientX - d.px;
    const dy = event.clientY - d.py;
    const raw = d.kind === "move"
      ? { ...d.rect, x: d.rect.x + dx, y: d.rect.y + dy }
      : { ...d.rect, w: d.rect.w + dx, h: d.rect.h + dy };
    setLiveRect(clampWindow(raw, viewport, stage));
  }
  function end(event: PointerEvent<HTMLElement>) {
    const d = drag.current;
    drag.current = null;
    try { event.currentTarget.releasePointerCapture(event.pointerId); } catch { /* jsdom */ }
    if (!d) return;
    const dx = event.clientX - d.px;
    const dy = event.clientY - d.py;
    if (dx === 0 && dy === 0) { setLiveRect(null); return; }
    const raw = d.kind === "move"
      ? { ...d.rect, x: d.rect.x + dx, y: d.rect.y + dy }
      : { ...d.rect, w: d.rect.w + dx, h: d.rect.h + dy };
    setLiveRect(null);
    setPrefs({ assistantWindow: clampWindow(raw, viewport, stage) });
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
    setPrefs({ assistantWindow: clampWindow({ ...rect, x: rect.x + delta[0]!, y: rect.y + delta[1]! }, viewport, stage) });
  }

  return (
    <section
      role="region"
      aria-label={words.window.label}
      className={`${css.window} ${css.come}`}
      style={{ left: rect.x, top: rect.y, width: rect.w, height: rect.h }}
    >
      <div
        className={css.bar}
        data-drag-bar
        tabIndex={0}
        aria-label={words.window.move}
        onPointerDown={(event) => start(event, "move")}
        onPointerMove={move}
        onPointerUp={end}
        onPointerCancel={() => { drag.current = null; setLiveRect(null); }}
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
      <div className={css.body}><Assistant /></div>
      {!stage && <ScenePreview />}
      <Composer />
      <span
        className={css.resize}
        aria-hidden="true"
        onPointerDown={(event) => start(event, "size")}
        onPointerMove={move}
        onPointerUp={end}
        onPointerCancel={() => { drag.current = null; setLiveRect(null); }}
      />
      {list && <ChatList onClose={() => setList(false)} />}
    </section>
  );
}
