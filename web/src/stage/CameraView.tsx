import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { live } from "../api/live";
import type { PanelStatus } from "../api/types.gen";
import { useNoPreview } from "../state/config";
import { usePanel, useStatus } from "../state/panel";
import type { SceneCamera } from "../state/scene3d";
import { text } from "../text/en";
import css from "./Stage.module.css";
import { useDrawnCamera } from "./useDrawnCamera";
import { useLiveRenderer } from "./useLiveRenderer";

const SIZES = { tile: { width: 320, fps: 15 }, large: { width: 960, fps: 30 } };

/** Why this camera shows no picture now; "" when one should come. `never`: why none can be made. */
function missing(status: PanelStatus, name: string, never: string | null): string {
  const camera = status.cameras[name];
  if (status.transitioning || ["DISCONNECTED", "CONNECTING"].includes(status.state)) return text.camera.connect;
  if (status.camera.preview === "off") return text.camera.off;
  if (!camera?.primary) return camera?.problem || never || "";
  if (camera.problem || status.camera.problem) return camera.problem || status.camera.problem || "";
  if (never) return never; // the agent calls a picture that never came old: that is not the reason
  // In a simulation `preview_stale` can be about the table view of the current panel.
  return status.worker_stale || (status.camera.preview_stale && !status.sim) ? text.camera.waiting : "";
}

export function LivePicture({ name, large }: { name: string; large: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    let next: Blob | null = null;
    let busy = false;
    let wanted = true;
    // Pictures that arrive while one is decoded replace each other: always the newest is drawn.
    async function draw() {
      busy = true;
      while (next && wanted) {
        const jpeg = next;
        next = null;
        try {
          const picture = await createImageBitmap(jpeg);
          const target = canvas.current;
          if (wanted && target) {
            if (target.width !== picture.width || target.height !== picture.height) Object.assign(target, { width: picture.width, height: picture.height });
            target.getContext("2d")!.drawImage(picture, 0, 0);
            setSeen(true);
          }
          picture.close();
        } catch { /* a broken picture: the next one follows */ }
      }
      busy = false;
    }
    const off = live.camera(name, SIZES[large ? "large" : "tile"], ({ jpeg }) => { next = jpeg; if (!busy) void draw(); });
    return () => { wanted = false; off(); };
  }, [name, large]);
  return <>
    <canvas ref={canvas} role="img" aria-label={text.ui.pictureOf(name)} className={css.picture} hidden={!seen} />
    {!seen && <p className={css.empty}>{text.camera.waiting}</p>}
  </>;
}

/** What a simulated camera sees, drawn here: as sharp as the 3D view at every size. */
function DrawnPicture({ name, seen, size }: { name: string; seen: SceneCamera; size: [number, number] }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const renderer = useLiveRenderer();
  const [width, height] = size;
  useEffect(() => renderer?.film(canvas.current!, seen, [width, height]), [renderer, seen, width, height]);
  // The status can still come while the joint values do not: then this would be a picture of before.
  const moving = useSyncExternalStore(live.onMoving, live.isMoving);
  return <>
    <canvas ref={canvas} role="img" aria-label={text.ui.pictureOf(name)} className={css.picture} hidden={!moving} />
    {!moving && <p className={css.empty}>{text.camera.waiting}</p>}
  </>;
}

export function CameraView({ name, large }: { name: string; large: boolean }) {
  const lost = usePanel((panel) => panel.link !== "open");
  const drawn = useDrawnCamera(name);
  const never = useNoPreview();
  const why = useStatus((status) => missing(status, name, drawn ? null : never), ""); // what is drawn here needs no picture
  if (why || lost) return <p className={css.empty}>{why || text.camera.waiting}</p>;
  if (drawn) return <DrawnPicture name={name} {...drawn} />;
  return <LivePicture name={name} large={large} />;
}
