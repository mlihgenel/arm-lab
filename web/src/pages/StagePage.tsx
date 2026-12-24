import type { Page } from "../routes";
import { StageLayout } from "../shell/StageLayout";
import { CameraStrip } from "../stage/CameraStrip";
import { Stage } from "../stage/Stage";
import { text } from "../text/en";
import { EmptyState } from "../ui";
import { Dock } from "./operate/Dock";
import { OperatePanel } from "./operate/OperatePanel";
import { RecordOverlay } from "./record/RecordOverlay";
import { RecordPanel } from "./record/RecordPanel";

/** Operate, Record and Run share one stage: changing between them stops no picture. */
export function StagePage({ page }: { page: Page }) {
  const panel = page === "operate" ? <OperatePanel /> : page === "record" ? <RecordPanel /> : <EmptyState title={text.empty.title(text.pages[page])} text={text.empty.text} />;
  return <StageLayout panel={panel} cameras={<CameraStrip page={page} />} dock={<Dock page={page} />}><Stage page={page} /><RecordOverlay /></StageLayout>;
}
