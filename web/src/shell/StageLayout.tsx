import { PanelRight } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode, type Ref } from "react";
import { useAssistantUi } from "../chat/assistantUi";
import { text } from "../text/en";
import { Button } from "../ui";
import { NOTHING_COVERED, SafeAreaContext, safeArea } from "./safeArea";
import css from "./StageLayout.module.css";
import { useWidth } from "./useWidth";

const TOP_BAR_PX = 64; // margin and height of TopBar where it floats

interface SideParts { box: Ref<HTMLDivElement>; open: boolean; floats: boolean; show: () => void; hide: () => void }
/** `asks`: names a question that the panel shows now. It opens for each one, whatever was chosen before.
 * `side`: instead of `panel`, all of the right side, also while it is closed. */
interface Props { children: ReactNode; asks?: string; panel?: ReactNode; side?: (parts: SideParts) => ReactNode; aside?: ReactNode; cameras?: ReactNode; dock?: ReactNode }

/** The working pages: the stage fills the window and the rest floats on it. On narrow windows
 * nothing floats and everything follows below the stage. The dock can never be hidden. */
export function StageLayout({ children, asks = "", panel, side: own, aside, cameras, dock }: Props) {
  const floats = useWidth(900);
  const wide = useWidth(1200);
  const [chosen, setChosen] = useState<boolean | null>(null);
  const [shut, setShut] = useState(""); // the question for which it was closed again
  const reveal = useAssistantUi((ui) => ui.revealSide);
  const seenReveal = useRef(reveal);
  useEffect(() => {
    if (reveal !== seenReveal.current) {
      seenReveal.current = reveal;
      setChosen(true);
    }
  }, [reveal]);
  const open = !floats || (asks ? shut !== asks : chosen ?? wide);
  const [area, setArea] = useState(NOTHING_COVERED);
  const layout = useRef<HTMLDivElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const side = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const left = useRef<HTMLDivElement>(null);
  const right = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const boxes = [stage, side, list, left, right].map((ref) => ref.current).filter((box) => box !== null);
    const measure = () => setArea((before) => {
      const dh = floats ? (right.current?.offsetHeight ?? 0) : 0;
      layout.current?.style.setProperty("--dock-height", `${dh}px`); // the panel ends above it
      if (useAssistantUi.getState().dockHeight !== dh) useAssistantUi.setState({ dockHeight: dh });
      const next = floats ? safeArea(stage.current!.getBoundingClientRect(), {
        top: TOP_BAR_PX,
        aside: list.current?.getBoundingClientRect() ?? null,
        panel: open ? side.current?.getBoundingClientRect() ?? null : null,
        bottom: [left, right].flatMap((ref) => ref.current?.getBoundingClientRect() ?? []),
      }) : NOTHING_COVERED;
      return JSON.stringify(next) === JSON.stringify(before) ? before : next;
    });
    measure();
    const observer = new ResizeObserver(measure);
    boxes.forEach((box) => observer.observe(box));
    return () => observer.disconnect();
  }, [floats, open]);
  useEffect(() => () => { if (useAssistantUi.getState().dockHeight !== 0) useAssistantUi.setState({ dockHeight: 0 }); }, []);

  const turn = () => { if (asks) setShut(open ? asks : ""); else setChosen(!open); };
  return (
    <div ref={layout} className={css.layout} data-floating={floats || undefined}>
      <div ref={stage} className={css.stage}><SafeAreaContext value={area}>{children}</SafeAreaContext></div>
      {dock && <div ref={right} role="group" aria-label={text.stage.dock} className={css.dock}>{dock}</div>}
      {aside && <div ref={list} role="group" aria-label={text.stage.aside} className={css.aside}>{aside}</div>}
      {panel && <div className={css.side}>
        {floats && <Button size="s" icon={PanelRight} aria-expanded={open} onClick={turn}>
          {open ? text.stage.hide : text.stage.show}</Button>}
        {open && <div ref={side} role="group" aria-label={text.stage.side} className={css.panel}>{panel}</div>}
      </div>}
      {own && <div className={css.side} data-box>{own({ box: side, open, floats, show: turn, hide: turn })}</div>}
      {cameras && <div ref={left} role="group" aria-label={text.stage.cameras} className={css.cameras}>{cameras}</div>}
    </div>
  );
}
