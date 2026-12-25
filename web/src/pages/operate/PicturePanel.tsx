import { command, connected, useRefusal } from "../../state/arm";
import { useStatus } from "../../state/panel";
import { text } from "../../text/en";
import { Panel, Segmented } from "../../ui";
import css from "./Operate.module.css";

const words = text.camera;
// "2" is the agent's low mode, the others limit the normal one.
const RATES: Record<string, { mode: string; fps?: number }> = {
  off: { mode: "off" }, "2": { mode: "low" }, "10": { mode: "normal", fps: 10 }, "15": { mode: "normal", fps: 15 }, "30": { mode: "normal", fps: 30 },
};
const WIDTHS = ["320", "640"];

/** How much of the live view is sent. Recordings do not depend on it. */
export function PicturePanel() {
  const rate = useStatus(({ camera }) => (camera.preview === "off" ? "off" : camera.preview === "low" ? "2" : String(Math.round(camera.preview_fps ?? 0))), "");
  const width = useStatus(({ camera }) => String(camera.preview_width ?? ""), "");
  const reachable = useStatus((status) => connected(status.state), false);
  const refused = useRefusal("preview_set");
  const rates = Object.keys(RATES).map((value) => ({ value, label: value === "off" ? words.off0 : value }));
  return (
    <Panel title={words.picture} tone="glass" collapsible closed>
      <div className={css.choice}><span>{words.rate}</span>
        <Segmented label={words.rate} value={rate} options={rates} disabled={Boolean(refused)} title={refused ?? undefined}
          onChange={(next) => { if (next !== rate) void command("preview_set", RATES[next]!); }} /></div>
      <div className={css.choice}><span>{words.width}</span>
        <Segmented label={words.width} value={width} options={WIDTHS.map((value) => ({ value, label: value }))} disabled={Boolean(refused)}
          title={refused ?? undefined} onChange={(next) => { if (next !== width) void command("preview_set", { width: Number(next) }); }} /></div>
      {reachable && <a href="/api/camera/snapshot.jpg" target="_blank" rel="noreferrer">{words.snapshot}</a>}
    </Panel>
  );
}
