import { create } from "zustand";
import { estop as sendEstop } from "../api/commands";
import { ApiError } from "../api/http";
import { changeControl, openSession, parsePairing, rememberLauncher } from "../api/session";
import { live } from "../api/live";
import { connectStatus } from "../api/status";
import type { PanelStatus } from "../api/types.gen";
import { text } from "../text/en";
import { addRoundTrip } from "./measure";

export interface Notice { id: number; tone: "ok" | "stop"; text: string; sticky: boolean; source: string }

interface Panel {
  access: "opening" | "open" | "refused" | "unreachable";
  link: "connecting" | "open" | "lost";
  status: PanelStatus | null;
  estop: "" | "sending" | "confirmed" | "failed";
  updated: boolean; // files of this version are gone: another one was installed
  notices: Notice[];
  mayTakeControl: boolean; takeUntil: number | null; // from the first answer of the agent on
}

export const emptyPanel: Panel = {
  access: "opening", link: "connecting", status: null, estop: "", updated: false, notices: [],
  mayTakeControl: true, takeUntil: null,
};
export const usePanel = create<Panel>(() => emptyPanel);
const { setState: set, getState: get } = usePanel;

/** Part of the last status, or `before` while there is none. Draws again only when it changes. */
export function useStatus<T>(select: (status: PanelStatus) => T, before: T): T {
  return usePanel((panel) => (panel.status ? select(panel.status) : before));
}

/** Whether the agent can answer for its device. While that is changed it refuses to list the models and
 * says that there are no datasets, although the status tells of the new device already. */
export const useDeviceReady = () => usePanel(({ link, status }) => link === "open" && !status?.transitioning);

/** Who has control. Nothing is known while the link is down. */
export function useSession() {
  const link = usePanel((panel) => panel.link);
  const operator = useStatus((status) => status.operator, false);
  const free = useStatus((status) => status.control_free, false);
  return { link, operator: link === "open" && operator, controlFree: link === "open" && free };
}

let noticeId = 0;
export function notify(notice: Partial<Notice> & { text: string }) {
  const made = { id: ++noticeId, tone: "stop" as const, sticky: false, source: "", ...notice };
  set({ notices: [...get().notices.filter(({ source, text }) => (source || text) !== (made.source || made.text)), made] });
}
export const dismiss = (which: (notice: Notice) => boolean) =>
  set({ notices: get().notices.filter((notice) => !which(notice)) });

const ESTOP_SHOWN_MS = 4000;
let estopTimer: ReturnType<typeof setTimeout> | undefined;
export async function pressEstop() {
  if (get().estop === "sending") return;
  clearTimeout(estopTimer);
  set({ estop: "sending" });
  const { confirmed, reason } = await sendEstop();
  set({ estop: confirmed ? "confirmed" : "failed" });
  if (!confirmed) {
    notify({ text: `${text.estop.failed}. ${reason}`, sticky: true, source: "estop" });
    return;
  }
  dismiss(({ source }) => source === "estop");
  estopTimer = setTimeout(() => set({ estop: "" }), ESTOP_SHOWN_MS);
}

export async function control(action: "take" | "release") {
  try { await changeControl(action); } catch (error) { notify({ text: (error as Error).message }); }
}

/** What is wrong with a camera, "" if nothing. The primary one has a longer explanation of its own. */
export function cameraProblem(status: PanelStatus, name: string): string {
  const camera = status.cameras[name];
  return (camera?.primary ? status.camera.problem : camera?.problem) ?? "";
}

// A reloaded page finds its own old connection still open for a moment; later is too late.
const TAKE_MS = 3000;
/** Every status passes here. A page that just opened takes control when nobody has it: with one
 * tab there is nothing to choose. Control that is released later stays free. */
export function receive(status: PanelStatus) {
  if (get().mayTakeControl && !status.worker_stale) { // a slow start of the agent does not count
    const until = get().takeUntil ?? Date.now() + TAKE_MS;
    set({ takeUntil: until, mayTakeControl: Date.now() <= until });
  }
  const ask = get().mayTakeControl && !status.operator && status.control_free && !status.worker_stale;
  if (ask) set({ mayTakeControl: false });
  if (status.operator) set({ mayTakeControl: false, takeUntil: 0 }); // had it: given back, it stays free
  const before = get().status;
  if (before && before.generation !== status.generation) live.forget(before.generation);
  set({ status, link: "open" });
  if (ask) void changeControl("take").catch(() => { if (get().takeUntil) set({ mayTakeControl: true }); }); // asks again with the next status, while there is time
}

/** Once per page load, outside React. */
export async function start() {
  // A new link pasted into this tab changes only the part after `#`: that loads nothing by itself.
  window.addEventListener("hashchange", () => {
    if (parsePairing(location.hash) !== null && get().access !== "open") location.reload();
  });
  const ticket = parsePairing(location.hash);
  const { hash } = location;
  if (ticket !== null) history.replaceState(null, "", location.pathname);
  try { await openSession(ticket); } catch (error) {
    set({ access: (error as ApiError).status === 0 ? "unreachable" : "refused" });
    return;
  }
  rememberLauncher(hash); // only from a link that the agent accepted
  set({ access: "open" });
  connectStatus({
    onStatus: receive,
    onLost: () => set({ link: "lost" }),
    onRefused: () => set({ access: "refused" }),
    onRoundTrip: addRoundTrip,
  });
}
