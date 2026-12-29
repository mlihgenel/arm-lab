import { Side } from "../chat/Side";
import type { Page } from "../routes";
import { useWatchChat } from "../state/chat";
import { useStatus } from "../state/panel";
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
  useWatchChat();
  const panel = page === "operate" ? <OperatePanel /> : page === "record" ? <RecordPanel /> : <RunPanel />;
  const asks = useStatus((status) => (page === "record" && status.job.phase === "review" ? status.job.phase_token ?? "" : ""), "");
  return <StageLayout asks={asks} side={(parts) => <Side {...parts} page={page} asks={asks} controls={panel} />} cameras={<CameraStrip page={page} />} dock={<Dock page={page} />}><Stage page={page} /><RecordOverlay /></StageLayout>;
}
