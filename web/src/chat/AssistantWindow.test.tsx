import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../App";
import { live as pictures } from "../api/live";
import { resetConfig } from "../state/config";
import { resetChat, useChat } from "../state/chat";
import { usePanel } from "../state/panel";
import { setPrefs, usePrefs } from "../state/prefs";
import { resetScenes } from "../state/scenes";
import { card, chat, chatAgent, kept, live, now, step, tell } from "../test/chat";
import { front, resetPanel, robot, screenWidth, status } from "../test/panel";

vi.mock("../stage/loadRenderer", () => ({ loadRenderer: async () => null }));

let agent: ReturnType<typeof chatAgent>;
let reducedMotion = false;

function setMedia(width: number, reduced = false) {
  reducedMotion = reduced;
  globalThis.matchMedia = ((query: string) => {
    const least = /min-width:\s*(\d+)px/.exec(query);
    const matches = least ? width >= Number(least[1]) : query.includes("prefers-reduced-motion") ? reducedMotion : false;
    return { media: query, matches, addEventListener() {}, removeEventListener() {} };
  }) as unknown as typeof matchMedia;
  Object.defineProperty(window, "innerWidth", { value: width, configurable: true });
  Object.defineProperty(window, "innerHeight", { value: 768, configurable: true });
}

beforeEach(() => {
  vi.useRealTimers();
  localStorage.clear();
  setPrefs({ views: {}, side: {}, chat: null, assistant: true, assistantForm: "dock", assistantWindow: null, assistantBubble: null });
  resetChat();
  resetConfig();
  resetScenes();
  setMedia(1366, false);
  location.hash = "#/operate";
  resetPanel({ sim: true, sim_scene: "cube", cameras: front });
  vi.spyOn(pictures, "camera").mockReturnValue(() => {});
  vi.spyOn(pictures, "joints").mockReturnValue(() => {});
  agent = chatAgent({ c1: chat([kept()], [card()]) });
  agent.also = (path) => ({
    "/api/robot": robot,
    "/api/config": { sim_switch_available: true, sim_switch: null, generation: 1, mode: "run", teleop: { port: "x" } },
    "/api/scenes": { scenes: [] },
    "/api/datasets": { datasets: [] },
    "/api/models": { models: [] },
    "/api/assistant/keys": { keys: [] },
    "/api/evaluations": { rounds: [], broken: [] },
    "/api/training": { runs: [], look: true, unknown: 0 },
  })[path];
});

async function mount(hash = "#/operate", state = now()) {
  location.hash = hash;
  render(<App />);
  await act(async () => tell(state));
}
async function go(hash: string) {
  await act(async () => {
    location.hash = hash;
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  });
}

test("transitions between docked, window, and bubble keep draft and never show two Composers", async () => {
  await mount("#/operate");
  expect(screen.getAllByRole("textbox", { name: "Message" })).toHaveLength(1);
  await userEvent.type(screen.getByRole("textbox", { name: "Message" }), "keep this draft");

  // Docked -> Window
  await userEvent.click(screen.getByRole("button", { name: "Open in a window" }));
  const win = screen.getByRole("region", { name: "Assistant window" });
  expect(within(win).getByRole("textbox", { name: "Message" })).toHaveValue("keep this draft");
  expect(screen.getAllByRole("textbox", { name: "Message" })).toHaveLength(1);
  expect(screen.getAllByRole("log")).toHaveLength(1);
  // Controls side panel stays visible without Assistant tab
  expect(screen.queryByRole("tab", { name: "Assistant" })).toBeNull();
  expect(screen.getByText("Joints")).toBeTruthy();

  // Navigate to Datasets: window and draft stay
  await go("#/datasets");
  expect(screen.getByRole("region", { name: "Assistant window" })).toBeTruthy();
  expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("keep this draft");

  // Window -> Bubble (only A spins, not speech bubble shell)
  await userEvent.click(screen.getByRole("button", { name: "Make it small" }));
  expect(screen.queryByRole("region", { name: "Assistant window" })).toBeNull();
  expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  const bubble = screen.getByRole("button", { name: "Open the assistant" });
  expect(bubble.querySelector("[data-spin]")).not.toBeNull();
  expect(bubble.querySelector("[data-bubble-shell]")?.getAttribute("data-spin")).toBeNull();
  // On Datasets default bottom-left: mirrored
  expect(bubble.closest("[data-mirror]")).not.toBeNull();

  // Bubble -> Window
  await userEvent.click(bubble);
  expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("keep this draft");

  // Window -> Docked on Operate
  await go("#/operate");
  await userEvent.click(screen.getByRole("button", { name: "Put it back in the panel" }));
  expect(screen.queryByRole("region", { name: "Assistant window" })).toBeNull();
  expect(screen.getByRole("tab", { name: "Assistant" })).toHaveAttribute("aria-selected", "true");
  expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("keep this draft");
  expect(screen.getAllByRole("textbox", { name: "Message" })).toHaveLength(1);
});

test("when docked on a page without a right panel, the top bar A button opens the window", async () => {
  await mount("#/datasets");
  expect(screen.queryByRole("region", { name: "Assistant window" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Open the assistant" }));
  expect(screen.getByRole("region", { name: "Assistant window" })).toBeTruthy();
  expect(usePrefs.getState().assistantForm).toBe("window");
});

test("window title bar supports arrow keys, Home reset, and double-click reset", async () => {
  setPrefs({ assistantForm: "window" });
  await mount("#/operate");
  const win = screen.getByRole("region", { name: "Assistant window" });
  const bar = win.querySelector<HTMLElement>("[data-drag-bar]")!;
  const startLeft = parseInt(win.style.left, 10);
  const startTop = parseInt(win.style.top, 10);

  bar.focus();
  await userEvent.keyboard("{ArrowRight}{ArrowDown}");
  expect(parseInt(win.style.left, 10)).toBeGreaterThan(startLeft);
  expect(parseInt(win.style.top, 10)).toBeGreaterThan(startTop);

  await userEvent.keyboard("{Home}");
  expect(parseInt(win.style.left, 10)).toBe(startLeft);
  expect(parseInt(win.style.top, 10)).toBe(startTop);

  await userEvent.keyboard("{ArrowRight}{ArrowRight}");
  expect(parseInt(win.style.left, 10)).toBeGreaterThan(startLeft);
  fireEvent.doubleClick(bar);
  expect(parseInt(win.style.left, 10)).toBe(startLeft);
});

test("Space on window title bar and bubble triggers E-STOP, while Space in Composer types", async () => {
  setPrefs({ assistantForm: "window" });
  await mount("#/operate");
  const bar = screen.getByRole("region", { name: "Assistant window" }).querySelector<HTMLElement>("[data-drag-bar]")!;
  bar.focus();
  await userEvent.keyboard(" ");
  expect(agent.posts.filter(({ path }) => path === "/api/estop")).toHaveLength(1);

  const box = screen.getByRole("textbox", { name: "Message" });
  await userEvent.type(box, "hi there");
  expect(box).toHaveValue("hi there");
  expect(agent.posts.filter(({ path }) => path === "/api/estop")).toHaveLength(1);

  await userEvent.click(screen.getByRole("button", { name: "Make it small" }));
  const bubble = screen.getByRole("button", { name: "Open the assistant" });
  bubble.focus();
  await userEvent.keyboard(" ");
  expect(agent.posts.filter(({ path }) => path === "/api/estop")).toHaveLength(2);
  // Space did NOT open the bubble
  expect(screen.queryByRole("region", { name: "Assistant window" })).toBeNull();
});

test("five bubble states, idle 5s tip, plain text reply, and Stop on non-stage page", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  setPrefs({ assistantForm: "window" });
  await mount("#/datasets");

  // Shrink -> idle tip shows for 5s then hides
  fireEvent.click(screen.getByRole("button", { name: "Make it small" }));
  expect(screen.getByText("Ask the assistant")).toBeTruthy();
  act(() => { vi.advanceTimersByTime(5100); });
  expect(screen.queryByText("Ask the assistant")).toBeNull();

  // Hover reveals idle tip again
  const wrap = screen.getByRole("button", { name: "Open the assistant" }).parentElement!;
  fireEvent.mouseEnter(wrap);
  expect(screen.getByText("Ask the assistant")).toBeTruthy();
  fireEvent.mouseLeave(wrap);
  expect(screen.queryByText("Ask the assistant")).toBeNull();

  // Working state: tool label + Stop button on Datasets (role="status" announces once)
  act(() => tell(now({ turn: live({ items: [step({ tool: "sim_scene_now", ok: null, s: null })] }) })));
  expect(screen.getByRole("button", { name: "Assistant is working. Open it" })).toBeTruthy();
  expect(screen.getByRole("status").textContent).toBe("Looking at the table");
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  expect(agent.posts.at(-1)).toEqual({ path: "/api/chat/stop", body: {} });

  // Waiting for move permission: question + dot
  act(() => tell(now({ turn: live({ question: { kind: "move", tool: "sim_run_model" } }) })));
  expect(screen.getByRole("button", { name: "Assistant waits for you. Open it" })).toBeTruthy();
  expect(screen.getByRole("status").textContent).toBe("Let it move the simulated arm?");

  // New reply arrives while minimized -> plain text first sentence, clears on open
  agent.chats.c1 = chat([kept({ items: [{ kind: "text", text: "**Cube is in the tray.** Second sentence." }] })]);
  await act(async () => tell(now({ turn: null, ended: { chat: "c1", turn: "t1", how: "done", error: null }, changes: { c1: 2 } })));
  expect(screen.getByRole("status").textContent).toBe("Cube is in the tray.");
  expect(screen.getByRole("button", { name: "Assistant answered. Open it" })).toBeTruthy();

  // Opening clears unread state
  fireEvent.click(screen.getByRole("button", { name: "Assistant answered. Open it" }));
  expect(screen.getByRole("region", { name: "Assistant window" })).toBeTruthy();
});

test("reduced motion disables spin animation and highlights bubble border when working", async () => {
  setMedia(1366, true);
  setPrefs({ assistantForm: "window" });
  await mount("#/datasets");
  await userEvent.click(screen.getByRole("button", { name: "Make it small" }));
  const bubble = screen.getByRole("button", { name: "Open the assistant" });
  expect(bubble.querySelector("[data-spin]")).toBeNull();
  act(() => tell(now({ turn: live({ items: [step({ tool: "sim_scene_now", ok: null, s: null })] }) })));
  expect(screen.getByRole("button", { name: "Assistant is working. Open it" }).querySelector("[data-busy-ring]")).not.toBeNull();
});

test("under 900px shows bubble and bottom sheet with no second Composer", async () => {
  setMedia(390, false);
  screenWidth(390);
  await mount("#/operate");
  // Controls only in Side, bubble shown
  expect(screen.queryByRole("tab", { name: "Assistant" })).toBeNull();
  expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  const bubble = screen.getByRole("button", { name: "Open the assistant" });
  await userEvent.click(bubble);
  const sheet = screen.getByRole("region", { name: "Assistant" });
  expect(within(sheet).getByRole("textbox", { name: "Message" })).toBeTruthy();
  expect(screen.getAllByRole("textbox", { name: "Message" })).toHaveLength(1);
  expect(within(sheet).queryByRole("button", { name: "Put it back in the panel" })).toBeNull();
  await userEvent.click(within(sheet).getByRole("button", { name: "Make it small" }));
  expect(screen.queryByRole("region", { name: "Assistant" })).toBeNull();
});

test("assistant does not appear in setup wizard or login screen, and never auto-opens during recording", async () => {
  setPrefs({ assistantForm: "bubble" });
  await mount("#/operate");
  expect(screen.getByRole("button", { name: "Open the assistant" })).toBeTruthy();

  // Setup mode hides it completely
  act(() => usePanel.setState({ status: status({ mode: "setup" }) }));
  expect(screen.queryByRole("button", { name: /assistant/i })).toBeNull();
  expect(screen.queryByRole("region", { name: /Assistant/ })).toBeNull();

  // Back to run mode, start recording -> stays bubble, never auto-opens
  act(() => usePanel.setState({ status: status({ state: "RECORDING", job: { phase: "recording", dataset: "d" } }) }));
  expect(screen.queryByRole("region", { name: "Assistant window" })).toBeNull();
  expect(screen.getByRole("button", { name: "Open the assistant" })).toBeTruthy();

  // Refused access (login screen) hides everything
  act(() => usePanel.setState({ access: "refused" }));
  expect(screen.queryByRole("button", { name: /assistant/i })).toBeNull();
  expect(useChat.getState()).toBeTruthy();
});

test.each([1366, 390])("a scene change outside Operate has a live camera and watch link at %i px", async (width) => {
  setMedia(width, true);
  setPrefs({ assistantForm: "window" });
  resetPanel({ sim: true, state: "IDLE", sim_scene: "cube", sim_scene_trying: true, sim_scene_undo: "one", cameras: front });
  await mount("#/datasets");
  expect(screen.getByRole("link", { name: "Watch on Operate" })).toHaveAttribute("href", "#/operate");
  expect(pictures.camera).toHaveBeenCalled();
  await go("#/operate");
  expect(screen.queryByRole("link", { name: "Watch on Operate" })).toBeNull();
});

test("short mobile sheet collapses live scene preview to the single Watch on Operate link", async () => {
  setMedia(390, true);
  Object.defineProperty(window, "innerHeight", { configurable: true, value: 450 });
  setPrefs({ assistantForm: "window" });
  resetPanel({ sim: true, state: "IDLE", sim_scene: "cube", sim_scene_trying: true, sim_scene_undo: "one", cameras: front });
  await mount("#/datasets");
  expect(screen.getByRole("link", { name: "Watch on Operate" })).toHaveAttribute("href", "#/operate");
  expect(pictures.camera).not.toHaveBeenCalled();
});

test("live drag stays clamped when viewport shrinks and cancels across 900px, ignoring foreign pointerId", async () => {
  setMedia(1366, false);
  setPrefs({ assistantForm: "window" });
  await mount("#/operate");
  const win = screen.getByRole("region", { name: "Assistant window" });
  const bar = win.querySelector<HTMLElement>("[data-drag-bar]")!;

  // Start dragging far right with pointerId 1
  fireEvent.pointerDown(bar, { button: 0, pointerId: 1, clientX: 100, clientY: 100 });
  fireEvent.pointerMove(bar, { pointerId: 1, clientX: 1100, clientY: 100 });
  expect(parseInt(win.style.left, 10)).toBeGreaterThan(800);

  // Second pointer must not hijack the active drag
  const leftBeforeForeign = parseInt(win.style.left, 10);
  fireEvent.pointerMove(bar, { pointerId: 2, clientX: 10, clientY: 10 });
  expect(parseInt(win.style.left, 10)).toBe(leftBeforeForeign);

  // Shrink viewport while still dragging -> immediately clamped inside 900px
  act(() => {
    setMedia(900, false);
    window.dispatchEvent(new Event("resize"));
  });
  const clampedLeft = parseInt(win.style.left, 10);
  const clampedW = parseInt(win.style.width, 10);
  expect(clampedLeft + clampedW).toBeLessThanOrEqual(900 - 12);

  // Lost pointer capture cancels active drag
  fireEvent(bar, new Event("lostpointercapture", { bubbles: true }));
  fireEvent.pointerMove(bar, { pointerId: 1, clientX: 500, clientY: 500 });
  expect(parseInt(win.style.left, 10)).toBeLessThan(200);
});

test("clicking a waiting bubble opens the other chat where the move permission question lives", async () => {
  agent.chats.c2 = chat([kept({ id: "t-old", text: "Run it" })]);
  setPrefs({ assistantForm: "bubble", chat: "c1" });
  await mount("#/operate");

  // Currently viewing c1, while move permission arrives for c2
  act(() => tell(now({ turn: live({ chat: "c2", id: "t-ask", question: { kind: "move", tool: "sim_run_model" } }) })));
  const bubble = screen.getByRole("button", { name: "Assistant waits for you. Open it" });
  await userEvent.click(bubble);

  expect(useChat.getState().chat).toBe("c2");
  expect(screen.getByRole("group", { name: "Let it move the simulated arm?" })).toBeTruthy();
});

test("form transitions transfer focus between bubble and window title bar", async () => {
  setPrefs({ assistantForm: "window" });
  await mount("#/operate");

  await userEvent.click(screen.getByRole("button", { name: "Make it small" }));
  const bubble = screen.getByRole("button", { name: "Open the assistant" });
  expect(document.activeElement).toBe(bubble);

  await userEvent.click(bubble);
  const bar = screen.getByRole("region", { name: "Assistant window" }).querySelector<HTMLElement>("[data-drag-bar]")!;
  expect(document.activeElement).toBe(bar);
});
