import { usePrefs } from "../state/prefs";
import { loadRobot } from "../state/robot";
import { useDrawnTheme } from "./drawnTheme";
import type { StageRenderer } from "./three/renderer";

let made: Promise<StageRenderer | null> | null = null;

function followTheme(renderer: StageRenderer) {
  const dark = matchMedia("(prefers-color-scheme: dark)");
  const apply = () => {
    const chosen = document.documentElement.dataset.theme;
    const theme = (chosen ? chosen === "dark" : dark.matches) ? "dark" : "light";
    renderer.setLook(theme);
    useDrawnTheme.setState({ theme });
  };
  new MutationObserver(apply).observe(document.documentElement, { attributeFilter: ["data-theme"] });
  dark.addEventListener("change", apply);
  apply();
}

/** The one 3D view of the page, made when it is first shown. Null: not possible in this browser. */
export function loadRenderer(): Promise<StageRenderer | null> {
  made ??= (async () => {
    const [{ createRenderer }, robot] = await Promise.all([import("./three/renderer"), loadRobot()]);
    const renderer = await createRenderer(robot, usePrefs.getState().graphics);
    if (!renderer) return null;
    followTheme(renderer);
    usePrefs.subscribe(({ graphics }, before) => { if (graphics !== before.graphics) renderer.setGraphics(graphics); });
    return renderer;
  })().catch(() => {
    made = null; // the agent did not answer: the next page tries again
    return null;
  });
  return made;
}
