import { useEffect, useEffectEvent, useState } from "react";
import type { Scene3d } from "../state/scene3d";
import { useDrawnTheme } from "./drawnTheme";
import { loadRenderer } from "./loadRenderer";
import css from "./ScenePicture.module.css";
import type { Places } from "./three/table";
import { useRendererState } from "./useRenderer";

export interface Arranged { drawn: Scene3d; places: Places }

const made = new Map<string, string>(); // by version and theme, until the page is loaded again
let last: Promise<unknown> = Promise.resolve();
export const forgetPictures = () => { made.clear(); last = Promise.resolve(); };

/** One at a time: they share the one canvas of the page. */
function draw(key: string, load: () => Promise<Arranged>, wanted: () => boolean): Promise<void> {
  const next = last.then(async () => {
    if (!wanted() || made.has(key)) return;
    const renderer = await loadRenderer();
    if (!renderer) return;
    const { drawn, places } = await load();
    const url = await renderer.picture(drawn, places);
    if (url) made.set(key, url);
  }).catch(() => { /* the card says what is wrong with the file */ });
  last = next;
  return next;
}

/** What a scene looks like. `version` changes with what is in it; the title beside it says which it is. */
export function ScenePicture({ version, load }: { version: string; load: () => Promise<Arranged> }) {
  const theme = useDrawnTheme((drawn) => drawn.theme);
  const state = useRendererState();
  const key = `${theme}.${version}`;
  const [, again] = useState(0);
  const read = useEffectEvent(() => load());
  useEffect(() => {
    if (state !== "ready" || made.has(key)) return;
    let shown = true;
    void draw(key, () => read(), () => shown).then(() => { if (shown) again((times) => times + 1); });
    return () => { shown = false; };
  }, [key, state]);
  if (state === "none") return null;
  return <div className={css.picture} data-picture>{made.has(key) && <img src={made.get(key)} alt="" />}</div>;
}
