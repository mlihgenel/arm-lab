import { text } from "../text/en";
import { loadRenderer } from "./loadRenderer";
import css from "./Stage.module.css";
import type { ViewName } from "./three/renderer";

const ANGLES: ViewName[] = ["home", "front", "side", "behind", "top"];

export const Angles = () => (
  <div role="group" aria-label={text.views.angle} className={css.angles}>
    {ANGLES.map((name) => <button key={name} type="button"
      onClick={() => void loadRenderer().then((renderer) => renderer?.setView(name))}>{text.views.angles[name]}</button>)}
  </div>
);
