import type { Page } from "../routes";
import { text } from "../text/en";
import css from "./Stage.module.css";
import { View } from "./Stage";
import { useStageView } from "./useStageView";
import { ViewLabel, viewName } from "./ViewLabel";

/** The views that are not large. A click changes places with the large one. */
export function CameraStrip({ page }: { page: Page }) {
  const { views, main, grid, show } = useStageView(page);
  if (grid) return null;
  return views.filter((view) => view !== main).map((view) => (
    <div key={view} className={css.tile}>
      <View view={view} large={false} />
      <button type="button" className={css.cover} aria-label={text.views.large(viewName(view))} onClick={() => show(view)} />
      <ViewLabel view={view} />
    </div>
  ));
}
