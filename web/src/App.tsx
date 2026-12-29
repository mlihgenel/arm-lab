import { lazy, Suspense, useEffect } from "react";
import { AssistantHost } from "./chat/AssistantHost";
import { Home } from "./pages/home/Home";
import { Settings } from "./pages/settings/Settings";
import { Scenes } from "./pages/scenes/Scenes";
import { StagePage } from "./pages/StagePage";
import { STAGE_PAGES, useRoute } from "./routes";
import { Banners } from "./shell/Banners";
import { EstopButton, useSpaceIsEstop } from "./shell/EstopButton";
import { NoAccess } from "./shell/NoAccess";
import { Rail } from "./shell/Rail";
import { TopBar } from "./shell/TopBar";
import { useWidth } from "./shell/useWidth";
import { deviceOf, useConfig } from "./state/config";
import { useWatchChat } from "./state/chat";
import { useWatchDevice } from "./state/events";
import { useWatchExperiments } from "./state/experiments";
import { useWatchFinishedJobs } from "./state/jobNews";
import { useWatchJobs } from "./state/jobs";
import { useWatchModel } from "./state/models";
import { usePanel, useStatus } from "./state/panel";
import { recordingNow, useWatchRecording } from "./state/recording";
import { ROLES } from "./state/setupRules";
import { useLeaveSetup } from "./state/setupSession";
import { RecordingSounds } from "./state/sounds";
import { text } from "./text/en";
import { DialogSafety } from "./ui";
import css from "./App.module.css";

const Activity = lazy(() => import("./pages/activity/Activity"));
const Datasets = lazy(() => import("./pages/datasets/Datasets"));
const Diagnostics = lazy(() => import("./pages/diagnostics/Diagnostics"));
const Editor = lazy(() => import("./pages/scenes/Editor"));
const Episodes = lazy(() => import("./pages/episodes/Episodes"));
const Setup = lazy(() => import("./pages/setup/Setup"));
const Training = lazy(() => import("./pages/training/Training"));
const Gallery = import.meta.env.DEV ? lazy(() => import("./pages/dev/Gallery")) : null;

export function App() {
  const { page: asked, parts, moved } = useRoute();
  const setup = useStatus((status) => status.mode === "setup", false);
  const page = setup ? "setup" : asked;
  const access = usePanel((panel) => panel.access);
  const edited = page === "scenes" && parts[0] === "edit" ? parts[1] : undefined;
  const wide = useWidth(900);
  const floats = wide && (STAGE_PAGES.includes(page) || edited !== undefined);
  const over = floats || (wide && page === "home"); // the bar lies on a stage
  const watched = page === "datasets" && parts[0] && parts[1] === "episodes" ? parts : undefined;
  const open = usePanel(({ link }) => link === "open");
  const device = deviceOf(useConfig());
  const recording = useStatus(recordingNow, false) && open;
  useSpaceIsEstop();
  useWatchRecording();
  useWatchModel();
  useWatchDevice();
  useWatchChat(!setup && page !== "setup" && access === "open");
  useLeaveSetup();
  useWatchJobs(page === "activity");
  useWatchFinishedJobs();
  useWatchExperiments();
  useEffect(() => {
    if (moved) { // Back does not lead into the old address again
      history.replaceState(null, "", moved);
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    }
    const place = page === "home" ? [text.title, device] : [text.pages[page], device, text.title];
    document.title = [recording && text.recordingTitle, ...place].filter(Boolean).join(" · ");
  }, [page, moved, recording, device]);
  useEffect(() => {
    const gone = (event: Event) => { event.preventDefault(); usePanel.setState({ updated: true }); };
    window.addEventListener("vite:preloadError", gone);
    return () => window.removeEventListener("vite:preloadError", gone);
  }, []);

  if (Gallery && location.hash === "#/dev/gallery") return <Suspense><Gallery /></Suspense>;
  if (access !== "open") return <NoAccess />;
  return (
    <DialogSafety value={<EstopButton />}>
      <div className={css.app}>
        {!setup && <Rail page={page} />}
        <div className={css.workspace}>
          <main className={css.main}>
            <TopBar page={page} floating={over} />
            <RecordingSounds />
            <Banners floating={floats} />
            <div className={css.scroll}>
              {page === "setup" ? <Suspense><Setup only={asked === "setup" ? ROLES.find((role) => role === parts[0]) : undefined} /></Suspense> : page === "home" ? <Home /> : STAGE_PAGES.includes(page) ? <StagePage page={page} /> : page === "settings" ? <Settings open={parts[0]} /> : edited ? <Suspense><Editor key={edited} name={edited} /></Suspense> : page === "scenes" ? <Scenes open={parts[0]} /> : watched ? <Suspense><Episodes key={watched[0]} dataset={watched[0]!} asked={watched[2] ?? "1"} /></Suspense> : page === "datasets" ? <Suspense><Datasets open={parts[0]} remove={parts[1] === "delete" ? parts[2] ?? "" : undefined} /></Suspense> : page === "training" ? <Suspense><Training parts={parts} /></Suspense> : page === "activity" ? <Suspense><Activity parts={parts} /></Suspense> : <Suspense><Diagnostics open={parts[0]} /></Suspense>}
            </div>
          </main>
          {!setup && page !== "setup" && <AssistantHost page={page} wide={wide} />}
        </div>
      </div>
    </DialogSafety>
  );
}
