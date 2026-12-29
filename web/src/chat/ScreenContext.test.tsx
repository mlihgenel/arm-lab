import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../App";
import { live as pictures } from "../api/live";
import { useDraft } from "../pages/scenes/useDraft";
import { resetChat } from "../state/chat";
import { resetConfig } from "../state/config";
import { resetHub, useHub } from "../state/hub";
import { useModels } from "../state/models";
import { usePanel } from "../state/panel";
import { setPrefs } from "../state/prefs";
import { useRecording } from "../state/recording";
import { resetScenes } from "../state/scenes";
import { resetSettings, useSettings } from "../state/settings";
import { useTraining } from "../state/training";
import { chat, chatAgent, kept, live, now, step, tell } from "../test/chat";
import { front, resetPanel, robot, screenWidth, status } from "../test/panel";

vi.mock("../stage/loadRenderer", () => ({ loadRenderer: async () => null }));

let agent: ReturnType<typeof chatAgent>;
const DS_ID = "a".repeat(64);
const RUN_ID = "881579a51296";

beforeEach(() => {
  localStorage.clear();
  setPrefs({ views: {}, side: {}, chat: null, assistant: true, assistantForm: "window", assistantWindow: null, assistantBubble: null });
  resetChat();
  resetConfig();
  resetHub();
  resetScenes();
  resetSettings();
  useDraft.setState({ name: "", scene: null, stored: null, dirty: false });
  useRecording.setState({
    datasets: [{ dataset_id: DS_ID, name: "red-cube-tray", root_kind: "write", episodes: 20, frames: 600, fps: 30 } as never],
    datasetsLoaded: true,
  });
  useTraining.setState({
    runs: [{ id: RUN_ID, dataset: "red-cube-tray", state: "done", steps: 40_000 } as never],
    loaded: true,
  });
  useModels.setState({
    rows: [{ id: RUN_ID, dataset: "red-cube-tray", steps: 40_000, finished_at: null, downloaded: true, problem: null, calibration_known: true, job: null, tries: [] }],
  });
  screenWidth(1366);
  location.hash = "#/datasets/" + DS_ID;
  resetPanel({ sim: true, sim_scene: "cube", cameras: front });
  vi.spyOn(pictures, "camera").mockReturnValue(() => {});
  vi.spyOn(pictures, "joints").mockReturnValue(() => {});
  agent = chatAgent({ c1: chat([kept()]) });
  agent.also = (path) => ({
    "/api/robot": robot,
    "/api/config": { sim_switch_available: true, sim_switch: null, generation: 1, mode: "run", teleop: { port: "x" } },
    "/api/scenes": { scenes: [{ name: "cube", title: "Cube", task: "Put the cube", builtin: true, revision: "r1", problem: null }] },
    "/api/datasets": { datasets: useRecording.getState().datasets },
    "/api/datasets/summary": { datasets: 1, episodes: 20, bytes: 0, pending: 0, by_source: { real: 0, sim: 1, mock: 0 }, tasks: [], attention: [], free_bytes: null },
    "/api/targets": { targets: [] },
    "/api/jobs": { jobs: [] },
    "/api/models": { models: useModels.getState().rows },
    "/api/assistant/keys": { keys: [] },
    "/api/chat": now(),
    "/api/hub": { state: "no_login", user: null, orgs: [], token_source: null, computer: "mac", checked_at: null, reason: null },
    "/api/hub/login": { state: "idle", user_code: null, url: null, expires_in: null, user: null, error: null, sign_in_problem: null, sign_out_problem: null },
    "/api/evaluations": { rounds: [], broken: [] },
    "/api/training": { runs: useTraining.getState().runs, look: true, unknown: 0 },
  })[path];
});

async function mount(hash: string, state = now()) {
  location.hash = hash;
  render(<App />);
  await act(async () => tell(state));
}

async function nav(hash: string) {
  await act(async () => {
    location.hash = hash;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
}

test("About chip shows on Datasets, sends about with message, and X omits it for one message", async () => {
  await mount(`#/datasets/${DS_ID}`);
  expect(screen.getByText(/About:/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Do not send what is on the screen" })).toBeTruthy();

  // Send with About active
  await userEvent.type(screen.getByRole("textbox", { name: "Message" }), "Check this{Enter}");
  const firstPost = agent.posts.find(({ path }) => path === "/api/chat/message")!;
  expect(firstPost.body).toMatchObject({ text: "Check this", about: { page: "datasets", id: DS_ID } });
  // When the turn arrives with `about`, the badge renders separately from the user text
  act(() => tell(now({
    turn: live({ id: "t-about", text: "Check this", about: { page: "datasets", id: DS_ID } }),
  })));
  expect(screen.getAllByText("About: red-cube-tray").length).toBeGreaterThanOrEqual(1);
  expect(screen.getByText("Check this")).toBeTruthy();
  act(() => tell(now({ turn: null })));

  // Dismiss About with X -> next message sends no `about`
  await userEvent.click(screen.getByRole("button", { name: "Do not send what is on the screen" }));
  expect(screen.queryByRole("button", { name: "Do not send what is on the screen" })).toBeNull();
  await userEvent.type(screen.getByRole("textbox", { name: "Message" }), "General question{Enter}");
  const secondPost = agent.posts.filter(({ path }) => path === "/api/chat/message")[1]!;
  expect((secondPost.body as Record<string, unknown>).about).toBeUndefined();

  // After sending that one message, chip returns for the open item
  expect(screen.getByRole("button", { name: "Do not send what is on the screen" })).toBeTruthy();

  // On Home there is no About chip, only page name is sent
  await nav("#/home");
  expect(screen.queryByRole("button", { name: "Do not send what is on the screen" })).toBeNull();
  await userEvent.type(screen.getByRole("textbox", { name: "Message" }), "Hello{Enter}");
  const thirdPost = agent.posts.filter(({ path }) => path === "/api/chat/message")[2]!;
  expect(thirdPost.body).toMatchObject({ text: "Hello", about: { page: "home" } });
});

test("page-aware suggestions appear only when the relevant item is there", async () => {
  await mount(`#/datasets/${DS_ID}`);
  expect(screen.getByRole("button", { name: "Is this ready to train?" })).toBeTruthy();

  await nav("#/datasets");
  expect(screen.queryByRole("button", { name: "Is this ready to train?" })).toBeNull();

  await nav("#/scenes/cube");
  expect(screen.getByRole("button", { name: "Change this scene" })).toBeTruthy();

  await nav(`#/training/run/${RUN_ID}`);
  expect(screen.getByRole("button", { name: "How did this training go?" })).toBeTruthy();

  await nav("#/run");
  expect(screen.getByRole("button", { name: "Pick a model and run it in its scene" })).toBeTruthy();
});

test("panel_open navigates only in the tab that sent the turn, and never over unsaved drafts, dialogs, or recordings", async () => {
  await mount("#/home");

  // 1. A turn sent by ANOTHER tab does NOT navigate this tab
  act(() => tell(now({
    turn: live({
      id: "other-turn",
      sent: "from-other-tab",
      items: [step({ tool: "panel_open", ok: true, link: `/#/training/run/${RUN_ID}` })],
    }),
  })));
  expect(location.hash).toBe("#/home");

  // 2. A turn sent by THIS tab navigates cleanly
  await userEvent.type(screen.getByRole("textbox", { name: "Message" }), "Open training{Enter}");
  const sent = (agent.posts.at(-1)!.body as { sent: string }).sent;
  act(() => tell(now({
    turn: live({
      id: "t-open-1",
      sent,
      items: [step({ tool: "panel_open", ok: true, link: `/#/training/run/${RUN_ID}` })],
    }),
  })));
  expect(location.hash).toBe(`#/training/run/${RUN_ID}`);

  // 3. Blocked when scene editor has unsaved draft, leaving link on the step row
  await nav("#/home");
  act(() => useDraft.setState({ dirty: true }));
  await userEvent.type(screen.getByRole("textbox", { name: "Message" }), "Open datasets{Enter}");
  const sent2 = (agent.posts.at(-1)!.body as { sent: string }).sent;
  act(() => tell(now({
    turn: live({
      id: "t-open-2",
      sent: sent2,
      items: [step({ tool: "panel_open", ok: true, link: `/#/datasets/${DS_ID}` })],
    }),
  })));
  expect(location.hash).toBe("#/home");
  expect(screen.getByRole("link", { name: "Open it" })).toHaveAttribute("href", `#/datasets/${DS_ID}`);
  act(() => useDraft.setState({ dirty: false }));

  // 4. Blocked when Settings has unsaved draft
  act(() => useSettings.setState({ draft: { "loop.record_hz": 20 } }));
  await userEvent.type(screen.getByRole("textbox", { name: "Message" }), "Open scenes{Enter}");
  const sent3 = (agent.posts.at(-1)!.body as { sent: string }).sent;
  act(() => tell(now({
    turn: live({
      id: "t-open-3",
      sent: sent3,
      items: [step({ tool: "panel_open", ok: true, link: "/#/scenes" })],
    }),
  })));
  expect(location.hash).toBe("#/home");
  act(() => useSettings.setState({ draft: {} }));

  // 5. Blocked while recording
  act(() => usePanel.setState({ status: status({ state: "RECORDING", job: { phase: "recording", dataset: "d" } }) }));
  await userEvent.type(screen.getByRole("textbox", { name: "Message" }), "Open operate{Enter}");
  const sent4 = (agent.posts.at(-1)!.body as { sent: string }).sent;
  act(() => tell(now({
    turn: live({
      id: "t-open-4",
      sent: sent4,
      items: [step({ tool: "panel_open", ok: true, link: "/#/operate" })],
    }),
  })));
  expect(location.hash).toBe("#/home");

  // 6. Blocked while a confirmation dialog is open
  act(() => usePanel.setState({ status: status({ state: "IDLE" }) }));
  const dlg = document.createElement("dialog");
  dlg.setAttribute("open", "");
  document.body.appendChild(dlg);
  try {
    await userEvent.type(screen.getByRole("textbox", { name: "Message" }), "Open settings{Enter}");
    const sent5 = (agent.posts.at(-1)!.body as { sent: string }).sent;
    act(() => tell(now({
      turn: live({
        id: "t-open-5",
        sent: sent5,
        items: [step({ tool: "panel_open", ok: true, link: "/#/settings" })],
      }),
    })));
    expect(location.hash).toBe("#/home");
  } finally {
    dlg.remove();
  }
});

test("panel_open stays put on Settings -> AI apps (typed name, pending create, one-time recipe), Panel assistant limit, and active Hub sign-in", async () => {
  await mount("#/settings/assistant");
  const askOpen = async (id: string, to: string) => {
    await userEvent.type(screen.getByRole("textbox", { name: "Message" }), `Open ${id}{Enter}`);
    const sent = (agent.posts.at(-1)!.body as { sent: string }).sent;
    act(() => tell(now({ turn: live({ id, sent, items: [step({ tool: "panel_open", ok: true, link: `/#/${to}` })] }) })));
  };

  // 1. Typing a key name blocks panel_open and keeps the Open it link
  const keyInput = screen.getByLabelText("Key name");
  await userEvent.type(keyInput, "unfinished app name");
  await askOpen("t-ai-dirty", "home");
  expect(location.hash).toBe("#/settings/assistant");
  expect(screen.getAllByRole("link", { name: "Open it" }).at(-1)).toHaveAttribute("href", "#/home");

  // 2. While key creation request is in flight (busy), panel_open is blocked; once created, one-time Connection recipe also blocks
  let finishCreate: (value: Response) => void = () => {};
  const origFetch = globalThis.fetch;
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    if (String(input) === "/api/assistant/keys" && init?.method === "POST") {
      return new Promise<Response>((resolve) => { finishCreate = resolve; });
    }
    return origFetch(input, init);
  });
  await userEvent.click(screen.getByRole("button", { name: "Make a key" }));
  await askOpen("t-ai-busy", "home");
  expect(location.hash).toBe("#/settings/assistant");

  await act(async () => {
    finishCreate(new Response(JSON.stringify({ id: "k1", key: "armlab_secret_once" }), { status: 200, headers: { "Content-Type": "application/json" } }));
  });
  await waitFor(() => expect(screen.getByText(/armlab_secret_once/)).toBeTruthy());
  await askOpen("t-ai-secret", "home");
  expect(location.hash).toBe("#/settings/assistant");

  // Dismissing the one-time recipe allows panel_open again
  await userEvent.click(screen.getByRole("button", { name: "Hide key" }));
  await askOpen("t-ai-clear", "datasets");
  expect(location.hash).toBe("#/datasets");

  // 3. Unsaved Panel assistant monthly limit blocks panel_open
  await nav("#/settings/assistant");
  const limitInput = screen.getByRole("textbox", { name: "Most it may cost a month" });
  await userEvent.clear(limitInput);
  await userEvent.type(limitInput, "25");
  await askOpen("t-limit-dirty", "home");
  expect(location.hash).toBe("#/settings/assistant");

  // 4. Active Hub sign-in with device code on Settings -> Accounts blocks panel_open
  await nav("#/settings/accounts");
  act(() => useHub.setState({
    login: { state: "waiting", user_code: "ABCD-1234", url: "https://huggingface.co/device", expires_in: 120, user: null, error: null, sign_in_problem: null, sign_out_problem: null },
  }));
  await waitFor(() => expect(screen.getByText("ABCD-1234")).toBeTruthy());
  await askOpen("t-hub-code", "home");
  expect(location.hash).toBe("#/settings/accounts");
});
