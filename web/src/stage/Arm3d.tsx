import { useEffect, useRef, type KeyboardEvent } from "react";
import { NOTHING_COVERED, useSafeArea } from "../shell/safeArea";
import { text } from "../text/en";
import { useLiveRenderer } from "./useLiveRenderer";
import { useRendererState } from "./useRenderer";
import css from "./Stage.module.css";

/** The place where the one 3D canvas is shown. `large`: it can be turned and zoomed. */
export function Arm3d({ large }: { large: boolean }) {
  const host = useRef<HTMLDivElement>(null);
  const renderer = useLiveRenderer();
  const state = useRendererState();
  const area = useSafeArea();
  useEffect(() => {
    const element = host.current!;
    renderer?.attach(element);
    return () => renderer?.detach(element);
  }, [renderer]);
  useEffect(() => { renderer?.setSafeArea(large ? area : NOTHING_COVERED); }, [renderer, large, area]);

  const press = (event: KeyboardEvent) => { if (large && renderer?.key(event.key, event.shiftKey)) event.preventDefault(); };
  return <>
    <div ref={host} className={css.canvas} tabIndex={large ? 0 : -1} role="img" aria-label={text.views.keys} onKeyDown={press} />
    {state !== "ready" && <p className={css.empty}>{state === "none" ? text.views.no3d : text.views.loading}</p>}
  </>;
}
