import type { Page } from "../routes";
import { StageLayout } from "../shell/StageLayout";
import { CameraStrip } from "../stage/CameraStrip";
import { Stage } from "../stage/Stage";
import { Dock } from "./operate/Dock";
import { OperatePanel } from "./operate/OperatePanel";
import { RecordOverlay } from "./record/RecordOverlay";
import { RecordPanel } from "./record/RecordPanel";
import { RunPanel } from "./run/RunPanel";

/** Operate, Record and Run share one stage: changing between them stops no picture. */
export function StagePage({ page }: { page: Page }) {
  const panel = page === "operate" ? <OperatePanel /> : page === "record" ? <RecordPanel /> : <RunPanel />;
  return <StageLayout panel={panel} cameras={<CameraStrip page={page} />} dock={<Dock page={page} />}><Stage page={page} /><RecordOverlay /></StageLayout>;
}
