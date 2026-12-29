import { Square } from "lucide-react";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type CSSProperties, type PointerEvent } from "react";
import { STAGE_PAGES, type Page } from "../routes";
import { useViewport } from "../shell/useWidth";
import { stop } from "../state/arm";
import { cardsOf, openChat, useChat } from "../state/chat";
import { usePhaseClock } from "../state/clock";
import { useStatus } from "../state/panel";
import { setPrefs, usePrefs, type BubblePos } from "../state/prefs";
import { text } from "../text/en";
import { Button } from "../ui";
import { openAssistantWindow, useAssistantUi } from "./assistantUi";
import { deriveBubbleState } from "./bubbleState";
import { LiveGripper } from "./LiveGripper";
import { StopChat } from "./StopChat";
import { BUBBLE_SIZE, clampBubble, defaultBubble, isMirrored } from "./windowGeometry";
import css from "./Window.module.css";

const BUBBLE_PATH = "M24 3h28a21 21 0 0 1 21 21v20a21 21 0 0 1-21 21h-1c2 4 6 7 10 8.5c-9 1-18-2-24-8.5H24A21 21 0 0 1 3 44V24A21 21 0 0 1 24 3Z";
const ACTIVE_ARM_STATES = new Set(["TELEOP", "RECORDING", "POLICY", "REPLAY", "RESETTING"]);

function useReducedMotion(): boolean {
  const query = "(prefers-reduced-motion: reduce)";
  return useSyncExternalStore((tell) => {
    const media = matchMedia(query);
    media.addEventListener("change", tell);
    return () => media.removeEventListener("change", tell);
  }, () => matchMedia(query).matches);
}

export function AssistantBubble({ page, narrow, unread }: { page: Page; narrow: boolean; unread: string }) {
  const stage = STAGE_PAGES.includes(page);
  const reducedMotion = useReducedMotion();
  const viewport = useViewport();
  const saved = usePrefs((prefs) => prefs.assistantBubble);
  const tip = useAssistantUi((ui) => ui.tip);
  const spinning = useAssistantUi((ui) => ui.spinning) && !reducedMotion;
  const dockHeight = useAssistantUi((ui) => ui.dockHeight);
  const focusTarget = useAssistantUi((ui) => ui.focusTarget);

  const turn = useChat((s) => s.now?.turn ?? null);
  const sending = useChat((s) => Boolean(s.sending));
  const justSent = useChat((s) => s.justSent);
  const chatId = useChat((s) => s.chat);
  const kept = useChat((s) => s.kept);
  const live = useChat((s) => s.live);
  const pressed = useChat((s) => s.pressed);

  const movingArm = useStatus((status) => status.assistant.moving, null);
  const armActive = useStatus((status) => ACTIVE_ARM_STATES.has(status.state), false);
  const durationS = useStatus((status) => status.job.duration_s ?? null, null);
  const needsClock = Boolean(movingArm && durationS !== null);
  const elapsedS = usePhaseClock(needsClock);

  const [dragPos, setDragPos] = useState<BubblePos | null>(null);
  const [hover, setHover] = useState(false);
  const [focused, setFocused] = useState(false);
  const drag = useRef<{ pointerId: number; px: number; py: number; ox: number; oy: number; far: boolean } | null>(null);
  const ignoreClick = useRef(false);
  const btnRef = useRef<HTMLButtonElement>(null);
  const programmaticFocus = useRef(false);

  useEffect(() => {
    if (narrow && drag.current) {
      drag.current = null;
      setDragPos(null);
    }
  }, [narrow]);

  useEffect(() => {
    if (focusTarget !== "bubble") return;
    useAssistantUi.setState({ focusTarget: null });
    programmaticFocus.current = true;
    btnRef.current?.focus();
    programmaticFocus.current = false;
  }, [focusTarget]);

  const cards = useMemo(
    () => Object.values(cardsOf({ kept, live, chat: chatId, pressed } as ReturnType<typeof useChat.getState>)),
    [kept, live, chatId, pressed],
  );

  const view = deriveBubbleState({
    turn,
    sending,
    justSent,
    movingArm,
    armActive,
    cards,
    unread,
    stage,
    elapsedS: needsClock ? elapsedS : null,
    durationS,
  });

  const basePos = saved
    ? clampBubble(saved, viewport, stage, dockHeight)
    : defaultBubble(viewport, stage, viewport.w >= 1200, dockHeight);
  const pos = clampBubble(dragPos ?? basePos, viewport, stage, dockHeight);
  const mirrored = !narrow && isMirrored(pos.x, viewport.w);
  const showLine = view.kind !== "idle" || tip || hover || focused;
  const gripperMode = view.busy ? "busy" : view.kind === "waiting" ? "waiting" : "idle";

  function onPointerDown(event: PointerEvent<HTMLButtonElement>) {
    if (narrow || event.button !== 0 || drag.current) return;
    drag.current = { pointerId: event.pointerId, px: event.clientX, py: event.clientY, ox: pos.x, oy: pos.y, far: false };
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* jsdom */ }
  }
  function onPointerMove(event: PointerEvent<HTMLButtonElement>) {
    const d = drag.current;
    if (!d || d.pointerId !== event.pointerId) return;
    const dx = event.clientX - d.px;
    const dy = event.clientY - d.py;
    if (Math.abs(dx) + Math.abs(dy) > 4) d.far = true;
    if (!d.far) return;
    setDragPos(clampBubble({ x: d.ox + dx, y: d.oy + dy }, viewport, stage, dockHeight));
  }
  function onPointerCancel(event?: PointerEvent<HTMLButtonElement>) {
    const d = drag.current;
    if (!d) return;
    if (event && event.pointerId !== undefined && d.pointerId !== event.pointerId) return;
    drag.current = null;
    setDragPos(null);
  }
  function onPointerUp(event: PointerEvent<HTMLButtonElement>) {
    const d = drag.current;
    if (!d || d.pointerId !== event.pointerId) return;
    drag.current = null;
    try { event.currentTarget.releasePointerCapture(event.pointerId); } catch { /* jsdom */ }
    if (!d.far) return;
    ignoreClick.current = true;
    setTimeout(() => { ignoreClick.current = false; }, 0);
    const next = clampBubble({ x: d.ox + (event.clientX - d.px), y: d.oy + (event.clientY - d.py) }, viewport, stage, dockHeight);
    setDragPos(null);
    setPrefs({ assistantBubble: next });
  }
  function open() {
    if (ignoreClick.current) { ignoreClick.current = false; return; }
    const activeTurn = useChat.getState().now?.turn;
    if (activeTurn?.question && activeTurn.chat && useChat.getState().chat !== activeTurn.chat) {
      void openChat(activeTurn.chat);
    }
    openAssistantWindow();
  }

  const style: CSSProperties | undefined = narrow ? undefined : mirrored
    ? { left: pos.x, top: pos.y, maxWidth: Math.max(BUBBLE_SIZE, viewport.w - pos.x - 12) }
    : { right: Math.max(12, viewport.w - pos.x - BUBBLE_SIZE), top: pos.y, maxWidth: Math.max(BUBBLE_SIZE, pos.x + BUBBLE_SIZE - 96) };

  return (
    <div
      className={css.ballWrap}
      style={style}
      data-mirror={mirrored || undefined}
      data-narrow={narrow || undefined}
      data-stage={stage || undefined}
      data-room={(!stage || undefined) && (narrow || !stage || undefined)}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onFocus={() => { if (!programmaticFocus.current) setFocused(true); }}
      onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocused(false); }}
    >
      {view.showStop && (view.useArmStop
        ? <Button variant="primary" icon={Square} className={css.come} onClick={() => void stop()}>{text.stop.label}</Button>
        : <span className={css.come}><StopChat variant="primary" /></span>)}
      <span className="visually-hidden" role="status">{view.kind !== "idle" ? view.statusText : ""}</span>
      {showLine && (
        <span className={`${css.say} ${css.come}`} aria-hidden={view.kind !== "idle" || undefined} onClick={open}>
          <span className={css.sayText}>{view.line}</span>
        </span>
      )}
      <button
        ref={btnRef}
        type="button"
        className={css.ballBtn}
        data-draggable={!narrow || undefined}
        aria-label={view.ariaLabel}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerUp}
        onPointerCancel={onPointerCancel}
        onLostPointerCapture={onPointerCancel}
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
