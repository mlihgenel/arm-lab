import { useEffect, useRef, useState } from "react";
import { live } from "../api/live";
import type { PanelStatus } from "../api/types.gen";
import { usePanel, useStatus } from "../state/panel";
import { text } from "../text/en";
import css from "./Stage.module.css";

/** A tile is up to 240 px wide. */
const sizeOf = (large: boolean) => (large ? { width: 960, fps: 30 } : { width: devicePixelRatio > 1 ? 480 : 320, fps: 15 });

/** Why this camera shows no picture now; "" when one should come. */
function missing(status: PanelStatus, name: string): string {
  const camera = status.cameras[name];
  if (status.transitioning || ["DISCONNECTED", "CONNECTING"].includes(status.state)) return text.camera.connect;
  if (status.camera.preview === "off") return text.camera.off;
  if (!camera?.primary) return camera?.problem ?? "";
  if (camera.problem || status.camera.problem) return camera.problem || status.camera.problem || "";
  // In a simulation `preview_stale` can be about the table view of the current panel.
  return status.worker_stale || (status.camera.preview_stale && !status.sim) ? text.camera.waiting : "";
}

function LivePicture({ name, large }: { name: string; large: boolean }) {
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
    const off = live.camera(name, sizeOf(large), ({ jpeg }) => { next = jpeg; if (!busy) void draw(); });
    return () => { wanted = false; off(); };
  }, [name, large]);
  return <>
    <canvas ref={canvas} role="img" aria-label={text.ui.pictureOf(name)} className={css.picture} hidden={!seen} />
    {!seen && <p className={css.empty}>{text.camera.waiting}</p>}
  </>;
}

export function CameraView({ name, large }: { name: string; large: boolean }) {
  const lost = usePanel((panel) => panel.link !== "open");
  const why = useStatus((status) => missing(status, name), "");
  if (why || lost) return <p className={css.empty}>{why || text.camera.waiting}</p>;
  return <LivePicture name={name} large={large} />;
}
