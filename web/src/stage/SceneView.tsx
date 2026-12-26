import { useEffect, useEffectEvent, useRef, useState } from "react";
import { useSafeArea } from "../shell/safeArea";
import { text } from "../text/en";
import { Angles } from "./Angles";
import { loadRenderer } from "./loadRenderer";
import css from "./Stage.module.css";
import type { Draft3d, Hands } from "./three/editing";
import type { StageRenderer } from "./three/renderer";
import { useRendererState } from "./useRenderer";

/** Whether keys mean something else there: writing, choosing, or a question that is open. */
export const types = (target: EventTarget | null) =>
  document.querySelector("dialog[open]") !== null || (target instanceof Element && target.closest("input, textarea, select, [role=radiogroup], [contenteditable]") !== null);

interface Props { draft: Draft3d; hands: Hands; push: (x: number, y: number) => void; label: string; hint: string }

/** The one 3D canvas while a scene is edited. `push`: an arrow key was pressed for what is selected. */
export function SceneView({ draft, hands, push, label, hint }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const [renderer, setRenderer] = useState<StageRenderer | null>(null);
  const state = useRendererState();
  const area = useSafeArea();
  const pick = useEffectEvent((...args: Parameters<Hands["pick"]>) => hands.pick(...args));
  const drag = useEffectEvent((...args: Parameters<Hands["drag"]>) => hands.drag(...args));
  const stretch = useEffectEvent((...args: Parameters<Hands["stretch"]>) => hands.stretch(...args));
  const drop = useEffectEvent(() => hands.drop());
  const lamp = useEffectEvent((...args: Parameters<Hands["lamp"]>) => hands.lamp(...args));
  const hang = useEffectEvent((...args: Parameters<Hands["hang"]>) => hands.hang(...args));
  const aim = useEffectEvent((...args: Parameters<Hands["aim"]>) => hands.aim(...args));

  useEffect(() => {
    const element = host.current!;
    let stop: (() => void) | undefined;
    let wanted = true;
    void loadRenderer().then((made) => {
      if (!wanted || !made) return;
      made.attach(element);
      made.edit({ pick: (id) => pick(id), drag: (...to) => drag(...to), stretch: (...to) => stretch(...to), drop: () => drop(), lamp: (index) => lamp(index), hang: (...to) => hang(...to), aim: (...to) => aim(...to) });
      setRenderer(made);
      stop = () => { made.edit(null); made.detach(element); };
    });
    return () => { wanted = false; stop?.(); };
  }, []);
  useEffect(() => { renderer?.showDraft(draft); }, [renderer, draft]);
  useEffect(() => { renderer?.setSafeArea(area); }, [renderer, area]);

  const press = useEffectEvent((event: KeyboardEvent) => {
    if (event.metaKey || event.ctrlKey || event.altKey || types(event.target)) return;
    const way = (draft.selected || draft.lamp !== null) && !event.shiftKey ? renderer?.push(event.key) : null;
    if (way) push(...way);
    else if (event.target !== host.current || !renderer?.key(event.key, event.shiftKey)) return;
    event.preventDefault();
  });
  useEffect(() => {
    const listen = (event: KeyboardEvent) => press(event);
    window.addEventListener("keydown", listen);
    return () => window.removeEventListener("keydown", listen);
  }, []);
  return (
    <div className={css.stage}>
      <div ref={host} className={css.canvas} tabIndex={0} role="application" aria-label={label} />
      {state === "ready" ? <div className={css.tools} style={{ top: area.top + 16, left: area.left + 20 }}><Angles /><p className={css.hint}>{hint}</p></div>
        : <p className={css.empty}>{state === "none" ? text.views.no3d : text.views.loading}</p>}
    </div>
  );
}
