import { Film, Grid2x2, Maximize } from "lucide-react";
import { useEffect } from "react";
import type { Page } from "../routes";
import { useSafeArea } from "../shell/safeArea";
import { useStatus } from "../state/panel";
import { recordingNow } from "../state/recording";
import { setPrefs, usePrefs } from "../state/prefs";
import { text } from "../text/en";
import { Button } from "../ui";
import { Angles } from "./Angles";
import { Arm3d } from "./Arm3d";
import { CameraView } from "./CameraView";
import { LastTest } from "./LastTest";
import css from "./Stage.module.css";
import { useCanDraw } from "./useDrawnCamera";
import { useRendererState } from "./useRenderer";
import { cameraOf, useStageView, type ViewId } from "./useStageView";
import { ViewLabel, viewName } from "./ViewLabel";

export function View({ view, large }: { view: ViewId; large: boolean }) {
  const camera = cameraOf(view);
  return camera === null ? <Arm3d large={large} /> : <CameraView key={camera} name={camera} large={large} />;
}

/** The large view behind the working pages, or all views side by side. */
export function Stage({ page }: { page: Page }) {
  const { views, main, grid, show, setGrid } = useStageView(page);
  const area = useSafeArea();
  const drawn = useRendererState() === "ready";
  const recorded = usePrefs((prefs) => prefs.recorded);
  const both = useCanDraw(cameraOf(grid ? views[1] ?? "3d" : main) ?? "");
  const turned = usePrefs((prefs) => prefs.turned);
  const timed = useStatus((status) => status.state === "POLICY" || recordingNow(status), false); // the clock has this place
  const learn = () => { if (!turned) setPrefs({ turned: true }); };
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey || document.querySelector("dialog[open]")) return;
      if ((event.target as HTMLElement).closest?.("input, textarea, select, [contenteditable]")) return;
      const view = /^[1-9]$/.test(event.key) ? views[Number(event.key) - 1] : undefined;
      if (view) show(view);
    };
    window.addEventListener("keydown", press);
    return () => window.removeEventListener("keydown", press);
  });
  const free = { top: area.top + (grid ? 60 : 16), right: area.right + 16, bottom: area.bottom + 16, left: area.left + 20 };
  return (
    <div className={css.stage}>
      {grid
        ? <div className={css.grid} style={{ inset: `${free.top}px ${free.right}px ${free.bottom}px ${free.left}px` }}>
            {views.map((view) => <section key={view} aria-label={viewName(view)} className={css.cell}>
              <View view={view} large={false} /><ViewLabel view={view} /></section>)}
          </div>
        : <section aria-label={text.views.main} data-view={main} className={css.main}
            onPointerMove={main === "3d" ? (event) => { if (event.buttons) learn(); } : undefined}>
            {main === "3d" ? <View view={main} large /> : <div className={css.clear} style={{ right: area.right }}><View view={main} large /></div>}
          </section>}
      <div className={css.tools} style={{ top: area.top + 16, left: free.left, right: free.right }}>
        {views.length > 1 && <Button size="s" icon={grid ? Maximize : Grid2x2} onClick={() => setGrid(!grid)}>{grid ? text.views.one : text.views.grid}</Button>}
        {both && <Button size="s" icon={Film} title={text.camera.why} onClick={() => setPrefs({ recorded: !recorded })}>{recorded ? text.camera.sharp : text.camera.recorded}</Button>}
        {!grid && (main !== "3d" ? <ViewLabel view={main} /> : drawn && <Angles />)}
        {!grid && main === "3d" && drawn && !turned && !timed && <p className={css.hint}>{matchMedia("(pointer: coarse)").matches ? text.views.hintTouch : text.views.hint}</p>}
        {page === "operate" && !grid && main === "3d" && <LastTest />}
      </div>
    </div>
  );
}
