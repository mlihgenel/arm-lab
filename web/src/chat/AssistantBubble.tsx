import { Square } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore, type CSSProperties, type PointerEvent } from "react";
import { STAGE_PAGES, type Page } from "../routes";
import { stop } from "../state/arm";
import { cardsOf, useChat } from "../state/chat";
import { usePhaseClock } from "../state/clock";
import { useStatus } from "../state/panel";
import { setPrefs, usePrefs, type BubblePos } from "../state/prefs";
import { text } from "../text/en";
import { Button } from "../ui";
import { openAssistantWindow, useAssistantUi } from "./assistantUi";
import { deriveBubbleState } from "./bubbleState";
import { LiveGripper } from "./LiveGripper";
import { StopChat } from "./StopChat";
import { BUBBLE_SIZE, clampBubble, defaultBubble, isMirrored, type Viewport } from "./windowGeometry";
import css from "./Window.module.css";

const BUBBLE_PATH = "M24 3h28a21 21 0 0 1 21 21v20a21 21 0 0 1-21 21h-1c2 4 6 7 10 8.5c-9 1-18-2-24-8.5H24A21 21 0 0 1 3 44V24A21 21 0 0 1 24 3Z";

function useReducedMotion(): boolean {
  const query = "(prefers-reduced-motion: reduce)";
  return useSyncExternalStore((tell) => {
    const media = matchMedia(query);
    media.addEventListener("change", tell);
    return () => media.removeEventListener("change", tell);
  }, () => matchMedia(query).matches);
}

function useViewport(): Viewport {
  const [size, setSize] = useState<Viewport>(() => ({ w: window.innerWidth, h: window.innerHeight }));
  useEffect(() => {
    const onResize = () => setSize({ w: window.innerWidth, h: window.innerHeight });
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return size;
}

export function AssistantBubble({ page, narrow, unread }: { page: Page; narrow: boolean; unread: string }) {
  const stage = STAGE_PAGES.includes(page);
  const reducedMotion = useReducedMotion();
  const viewport = useViewport();
  const saved = usePrefs((prefs) => prefs.assistantBubble);
  const tip = useAssistantUi((ui) => ui.tip);
  const spinning = useAssistantUi((ui) => ui.spinning) && !reducedMotion;
  const chatState = useChat();
  const movingArm = useStatus((status) => status.assistant.moving, null);
  const durationS = useStatus((status) => status.job.duration_s ?? null, null);
  const elapsedS = usePhaseClock();

  const [dragPos, setDragPos] = useState<BubblePos | null>(null);
  const [hover, setHover] = useState(false);
  const [focused, setFocused] = useState(false);
  const drag = useRef<{ px: number; py: number; ox: number; oy: number; far: boolean } | null>(null);
  const ignoreClick = useRef(false);

  const view = deriveBubbleState({
    turn: chatState.now?.turn ?? null,
    sending: Boolean(chatState.sending),
    justSent: chatState.justSent,
    movingArm,
    cards: Object.values(cardsOf(chatState)),
    unread,
    stage,
    elapsedS: movingArm && durationS !== null ? elapsedS : null,
    durationS,
  });

  const basePos = saved
    ? clampBubble(saved, viewport, stage)
    : defaultBubble(viewport, stage, viewport.w >= 1200);
  const pos = dragPos ?? basePos;
  const mirrored = !narrow && isMirrored(pos.x, viewport.w);
  const showLine = view.kind !== "idle" || tip || hover || focused;
  const gripperMode = view.busy ? "busy" : view.kind === "waiting" ? "waiting" : "idle";

  function onPointerDown(event: PointerEvent<HTMLButtonElement>) {
    if (narrow || event.button !== 0) return;
    drag.current = { px: event.clientX, py: event.clientY, ox: pos.x, oy: pos.y, far: false };
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* jsdom */ }
  }
  function onPointerMove(event: PointerEvent<HTMLButtonElement>) {
    const d = drag.current;
    if (!d) return;
    const dx = event.clientX - d.px;
    const dy = event.clientY - d.py;
    if (Math.abs(dx) + Math.abs(dy) > 4) d.far = true;
    if (!d.far) return;
    setDragPos(clampBubble({ x: d.ox + dx, y: d.oy + dy }, viewport, stage));
  }
  function onPointerUp(event: PointerEvent<HTMLButtonElement>) {
    const d = drag.current;
    drag.current = null;
    try { event.currentTarget.releasePointerCapture(event.pointerId); } catch { /* jsdom */ }
    if (!d?.far) return;
    ignoreClick.current = true;
    const next = clampBubble({ x: d.ox + (event.clientX - d.px), y: d.oy + (event.clientY - d.py) }, viewport, stage);
    setDragPos(null);
    setPrefs({ assistantBubble: next });
  }
  function open() {
    if (ignoreClick.current) { ignoreClick.current = false; return; }
    openAssistantWindow();
  }

  const style: CSSProperties | undefined = narrow ? undefined : mirrored
    ? { left: pos.x, top: pos.y }
    : { right: Math.max(12, viewport.w - pos.x - BUBBLE_SIZE), top: pos.y };

  return (
    <div
      className={css.ballWrap}
      style={style}
      data-mirror={mirrored || undefined}
      data-narrow={narrow || undefined}
      data-room={narrow || !stage || undefined}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onFocus={() => setFocused(true)}
      onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocused(false); }}
    >
      {view.showStop && (view.useArmStop
        ? <Button variant="primary" icon={Square} className={css.come} onClick={() => void stop()}>{text.stop.label}</Button>
        : <span className={css.come}><StopChat variant="primary" /></span>)}
      {showLine && (
        <span className={`${css.say} ${css.come}`} role="status" onClick={open}>
          <span className={css.sayText}>{view.line}</span>
        </span>
      )}
      <button
        type="button"
        className={css.ballBtn}
        data-draggable={!narrow || undefined}
        aria-label={view.ariaLabel}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={() => { drag.current = null; setDragPos(null); }}
        onClick={open}
      >
        <span className={view.kind === "waiting" ? css.hop : css.steady}>
          <span className={css.talk}>
            <svg viewBox="0 0 76 76" width={narrow ? 72 : 76} height={narrow ? 72 : 76} aria-hidden="true" className={css.shell} data-bubble-shell>
              <path
                className={view.busy ? css.ring : undefined}
                data-busy-ring={view.busy || undefined}
                d={BUBBLE_PATH}
                fill="var(--raised)"
                stroke={view.busy && reducedMotion ? "var(--accent)" : "var(--strong)"}
                strokeWidth={view.busy && reducedMotion ? 4 : 1.2}
              />
            </svg>
            <span className={css.inner}>
              <span className={`${css.spinWrap} ${spinning ? css.once : ""}`} data-spin={spinning || undefined}>
                <LiveGripper size={narrow ? 46 : 48} mode={gripperMode} reducedMotion={reducedMotion} />
              </span>
            </span>
            {view.dot && <span className={css.dot} aria-hidden="true" />}
          </span>
        </span>
      </button>
    </div>
  );
}
