import type { Page } from "../routes";
import { StageLayout } from "../shell/StageLayout";
import { CameraStrip } from "../stage/CameraStrip";
import { Stage } from "../stage/Stage";
import { text } from "../text/en";
import { EmptyState } from "../ui";
import { Dock } from "./operate/Dock";
import { OperatePanel } from "./operate/OperatePanel";

/** Operate, Record and Run share one stage: changing between them stops no picture. */
export function StagePage({ page }: { page: Page }) {
  const panel = page === "operate" ? <OperatePanel /> : <EmptyState title={text.empty.title(text.pages[page])} text={text.empty.text} />;
  return <StageLayout panel={panel} cameras={<CameraStrip page={page} />} dock={<Dock />}><Stage page={page} /></StageLayout>;
}
