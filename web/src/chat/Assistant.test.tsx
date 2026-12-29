import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { useSpaceIsEstop } from "../shell/EstopButton";
import { ask, newChat, openChat, resetChat, useChat, watchChat, type ChatNow, type KeptTurn } from "../state/chat";
import { useModels } from "../state/models";
import { usePrefs } from "../state/prefs";
import { card, chat, chatAgent, drop, kept, live, now, step, tell } from "../test/chat";
import { resetPanel, status } from "../test/panel";
import { usePanel } from "../state/panel";
import { Assistant } from "./Assistant";
import { Composer } from "./Composer";

function Page() { useSpaceIsEstop(); return <><Assistant /><Composer /></>; }
let agent: ReturnType<typeof chatAgent>;
const start = (state: ChatNow = now(), chats: Parameters<typeof chatAgent>[0] = { c1: chat([]) }) => {
  agent = chatAgent(chats);
  render(<Page />);
  act(() => { watchChat(); tell(state); });
};
const open = async (turns: KeptTurn[], cards = [] as ReturnType<typeof card>[], state = now()) => {
  start(state, { c1: chat(turns, cards) });
  await act(() => openChat("c1"));
};
const say = (state: Partial<ChatNow>) => act(() => tell(now(state)));
const statusOf = (over: object) => usePanel.setState({ status: status(over) });
const box = () => screen.getByRole("textbox", { name: "Message" });
const press = (name: string | RegExp) => userEvent.click(screen.getByRole("button", { name }));
const posts = () => agent.posts.map(({ path, body }) => { const rest = { ...(body as object) } as { sent?: string }; delete rest.sent; return [path.replace("/api/chat", ""), rest]; });
beforeEach(() => { localStorage.clear(); usePrefs.setState({ chat: null }); resetChat(); resetPanel({ sim: true, sim_scene: "cube" }); });

test("an empty chat asks what the arm should do, and an example is only a message", async () => {
  start();
  expect(screen.getByText("What should the arm do?")).toBeTruthy();
  await press("Put the cube in the tray");
  expect(posts()).toEqual([["/message", { text: "Put the cube in the tray", chat: null }]]);
});

test("a message is sent with Enter; Shift and Enter make a new line, and a word that is being composed is not sent", async () => {
  start();
  await userEvent.type(box(), "one{Shift>}{Enter}{/Shift}two");
  expect(agent.posts).toEqual([]);
  const { fireEvent } = await import("@testing-library/react");
  fireEvent.keyDown(box(), { key: "Enter", isComposing: true });
  expect(agent.posts).toEqual([]);
  await userEvent.type(box(), "{Enter}");
  expect(posts()).toEqual([["/message", { text: "one\ntwo", chat: null }]]);
  expect(box()).toHaveValue("");
  await userEvent.type(box(), "  {Enter}");
  expect(agent.posts).toHaveLength(1);
});

test("the examples are about what is on the table and what was tested", async () => {
  start();
  expect(screen.queryByRole("button", { name: /last test/ })).toBeNull(); // there was none
  act(() => statusOf({ sim: true, sim_scene: "desk" }));
  expect(screen.getByRole("button", { name: "Do the task of this scene" })).toBeTruthy();
  act(() => statusOf({ sim: false, sim_scene: null }));
  expect(screen.queryByRole("button", { name: "Do the task of this scene" })).toBeNull();
});

test("a message is seen from the moment it is sent, also while the assistant still starts", async () => {
  start();
  act(() => useChat.setState(({ picked }) => ({ sending: "Look at the table", sendingFrom: picked, sentAs: "m1" })));
  expect(screen.getByText("Look at the table")).toBeTruthy();
  expect(screen.getByText("Thinking…")).toBeTruthy();
  expect(screen.queryByText("What should the arm do?")).toBeNull();
  await act(async () => tell(now({ turn: live({ sent: "m1", text: "Look at the table" }) })));
  expect(screen.getAllByText("Look at the table")).toHaveLength(1);
});

test("while it answers, the sum is the most that it can come to", () => {
  start();
  expect(screen.getByText("$0.16 of $10 this month")).toBeTruthy();
  say({ turn: live() });
  expect(screen.getByText("At most $0.16 of $10")).toBeTruthy();
});

test("steps show what goes on, what came back and what did not work", async () => {
  start();
  act(() => newChat());
  await act(async () => { useChat.setState(({ picked }) => ({ sending: "Put the cube in the tray", sendingFrom: picked, sentAs: "m1" })); tell(now({ turn: live({ sent: "m1", items: [
    step({ tool: "sim_scene_now", s: 0.4, came: '{"objects": 2}', link: "/#/scenes" }), step({ tool: "arm_status", came: '{"state": "IDLE"}' }), { kind: "text", text: "I see **one** cube." },
    step({ tool: "dataset_list", ok: false, came: "Ask dataset_list for the names.", why: "" }), step({ ok: null, s: null }),
  ] }) })); });
  const log = screen.getByRole("log");
  expect(within(log).getByText("Put the cube in the tray")).toBeTruthy();
  expect(within(log).getByText("Looked at the table")).toBeTruthy();
  expect(within(log).getByText("one").tagName).toBe("STRONG");
  expect(within(log).getByText("Running a model")).toBeTruthy();
  expect(log).toHaveAttribute("aria-busy", "true");
  await press(/Read the datasets.*did not work/);
  expect(within(log).getByText("Ask the assistant what was wrong.")).toBeTruthy();
  expect(within(log).getByRole("button", { name: /Looked at the arm/ })).toBeDisabled(); // there is nothing more
  await press(/Looked at the table/);
  expect(log.textContent).not.toMatch(/[{}"]|dataset_list/); // nothing that was written for the model
  expect(within(log).getByRole("link", { name: "Open it" })).toHaveAttribute("href", "#/scenes");
});

test("a turn is stopped from the box, and what was typed meanwhile stays", async () => {
  start(now({ turn: live() }));
  await userEvent.type(box(), "and then");
  await press("Stop");
  expect(posts()).toEqual([["/stop", {}]]);
  say({ turn: live({ stopping: true }) });
  expect(screen.getByRole("button", { name: "Stopping…" })).toBeDisabled();
  expect(box()).toHaveValue("and then");
});

test("the word dur goes out while the assistant answers", async () => {
  start(now({ turn: live() }));
  await userEvent.type(box(), "dur{Enter}");
  expect(posts()).toEqual([["/message", { text: "dur", chat: "c1" }]]);
});

test("the arm moves only after a person said so", async () => {
  start(now({ turn: live({ question: { kind: "move", tool: "sim_run_model" }, items: [step({ ok: null, s: null })] }) }));
  const asks = screen.getByRole("group", { name: "Let it move the simulated arm?" });
  await userEvent.click(within(asks).getByRole("button", { name: "Not now" }));
  await userEvent.click(within(asks).getByRole("button", { name: "Allow" }));
  expect(agent.posts.map(({ path }) => path)).toEqual(["/api/chat/answer", "/api/cmd"]);
  expect(agent.posts[1]!.body).toMatchObject({ type: "assistant_allow", args: { on: true } });
  act(() => usePanel.setState({ status: status({ sim: true, state: "ESTOP" }) }));
  expect(within(asks).getByRole("button", { name: "Allow" })).toBeDisabled();
  say({ turn: live() });
  expect(screen.queryByRole("group", { name: "Let it move the simulated arm?" })).toBeNull();
});

test("a card stands behind its step and begins once", async () => {
  await open([kept({ items: [step({ tool: "episodes_generate", card: "k1" }), { kind: "text", text: "Press Start." }] })], [card()]);
  const shown = screen.getByRole("group", { name: 'Make 40 episodes of "red-cube"' });
  expect(within(shown).getByText("far-cubes")).toBeTruthy();
  expect(within(shown).getByText("Runs on this computer and costs nothing.")).toBeTruthy();
  await userEvent.dblClick(within(shown).getByRole("button", { name: "Start" }));
  expect(posts()).toEqual([["/c1/cards/k1", { outcome: "started"}]]);
  agent.chats.c1 = chat([kept({ items: [step({ tool: "episodes_generate", card: "k1" })] })], [card({ outcome: "started", job: "j1" })]);
  await act(async () => tell(now({ changes: { c1: 1 } })));
  expect(within(shown).queryByRole("button")).toBeNull();
  expect(within(shown).getByText("Started")).toBeTruthy();
  expect(within(shown).getByRole("link", { name: "Follow it" })).toHaveAttribute("href", "#/activity/j1");
});

test.each([
  ["declined", "Not now", null], ["changed", /It did not start/, null], ["starting", /nobody noted what became of it/, "#/activity"],
] as const)("a card that is %s has no button", async (outcome, words, to) => {
  await open([kept()], [card({ outcome })]); // also when its step was not kept
  const shown = screen.getByRole("group", { name: /Make 40 episodes/ });
  expect(within(shown).getByText(words)).toBeTruthy();
  expect(within(shown).queryByRole("button")).toBeNull();
  expect(within(shown).queryByRole("link")?.getAttribute("href") ?? null).toBe(to);
});

test("a card about something that has changed cannot be started, only put away", async () => {
  await open([kept()], [card({ changed: true })]);
  expect(screen.getByRole("button", { name: "Start" })).toBeDisabled();
  expect(screen.getByText("This was changed since. Ask for it again.")).toBeTruthy();
  await press("Not now");
  expect(posts()).toEqual([["/c1/cards/k1", { outcome: "declined"}]]);
});

test("what is good to know first stands on a card until it is decided", async () => {
  const warnings = ["It learns from 50 episodes.", "The gripper camera does not see it from 28 % of its start area."];
  await open([kept()], [card({ warnings }), card({ id: "k2", title: "Another", outcome: "started", job: "j1", warnings }), card({ id: "k3", title: "Without" })]);
  const lists = screen.getAllByRole("list", { name: "Good to know first" });
  expect(lists).toHaveLength(1);
  expect(screen.getAllByText("Good to know first")).toHaveLength(1); // for the eyes too
  expect(within(lists[0]!).getAllByRole("listitem").map((one) => one.textContent)).toEqual(warnings);
  expect(within(screen.getByRole("group", { name: 'Make 40 episodes of "red-cube"' })).getByRole("button", { name: "Start" })).toBeEnabled(); // it stops nothing
});

test("a paid training leads to its price, and nothing starts here", async () => {
  const body = { dataset: "far-cubes", dataset_id: "d 1", continue_from: null, steps: 40000, batch_size: null, size: [240, 100], reason: "Far cubes were missed." };
  await open([kept()], [card({ kind: "training", title: 'Train on "far-cubes"', body })]);
  expect(screen.getByText("Far cubes were missed.")).toBeTruthy();
  expect(screen.getByText("40,000")).toBeTruthy();
  expect(screen.getByRole("link", { name: "See the price" })).toHaveAttribute("href", "#/training/new/dataset/d%201/chat-c1-k1");
  expect(screen.queryByRole("button", { name: "Start" })).toBeNull();
  expect(agent.posts).toEqual([]);
});

test("a refused key is replaced with a command that asks for one", async () => {
  await open([kept({ how: "key", items: [] })]);
  expect(screen.getByText("armlab assistant setup --new-key").tagName).toBe("CODE");
});

test.each([
  [{ how: "provider", error: "money" }, /no credit left/, null], [{ how: "provider", error: "busy" }, /Wait a minute/, "Try again"], [{ how: "provider", error: "down" }, /problem on its side/, "Try again"],
  [{ how: "provider", error: "silent" }, /in time/, "Try again"], [{ how: "provider", error: "unreachable" }, /on the internet/, "Try again"], [{ how: "provider", error: "other" }, /did not accept/, null],
  [{ how: "provider", error: "Error code: 400 - {'type': 'error'}" }, /problem on its side/, "Try again"], [{ how: "failed" }, /not affected/, "Try again"], [{ how: "failed", error: "unsaved" }, /could not be saved/, null],
  [{ how: "refused" }, /in another way/, null], [{ how: "key" }, /refused the key/, null], [{ how: "history" }, /cannot go on/, "New chat"], [{ how: "cancelled" }, /You stopped it/, null],
  [{ how: "limit", error: "month" }, /limit of this month/, "Change the limit"], [{ how: "limit", error: "context" }, /too long/, "New chat"], [{ how: "limit", error: "turn" }, /most that one may cost/, null],
  [{ how: "limit", error: "disk" }, /disk/, null], [{ how: "limit", error: "steps" }, /very much/, null], [{ how: "limit", error: "length" }, /cut off/, null],
] as const)("after %o the person reads what happened and what helps", async (end, words, action) => {
  await open([kept({ ...end, items: [] })]);
  expect(within(screen.getByRole("log")).getByText(words)).toBeTruthy();
  if (!action) return;
  const there = screen.queryByRole("button", { name: action }) ?? screen.getByRole("link", { name: action });
  await userEvent.click(there);
  if (action === "Try again") expect(posts()).toEqual([["/message", { text: "Put the cube in the tray", chat: "c1" }]]);
  if (action === "New chat") expect(useChat.getState().chat).toBeNull();
  if (action === "Change the limit") expect(there).toHaveAttribute("href", "#/settings/assistant");
});

test("only the last turn offers what helps", async () => {
  await open([kept({ how: "provider" }), kept({ id: "t2" })]);
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
});

test("a message that was refused says why under the chat", async () => {
  start();
  agent.refuse["/api/chat/message"] = { code: "month", error: "You set $10 a month. About $10.02 is used." };
  await userEvent.type(box(), "Test it{Enter}");
  expect(screen.getByRole("alert").textContent).toContain("About $10.02 is used.");
  expect(screen.getByRole("link", { name: "Change the limit" })).toBeTruthy();
  expect(box()).toHaveValue("Test it");
});

test.each([["not_installed", "The assistant is not installed"], ["no_key", "No key for Anthropic was found"]] as const)("%s: the panel says how, and never asks for a key", (setup, title) => {
  start(now({ setup }));
  expect(screen.getByText(title)).toBeTruthy();
  expect(screen.getByText("armlab assistant setup").tagName).toBe("CODE");
  expect(screen.queryByRole("textbox")).toBeNull();
});

test("without control the chat is read, and nothing can be pressed but Stop", async () => {
  await open([kept()], [card()], now({ turn: live({ id: "t2", question: { kind: "move", tool: "sim_home" } }) }));
  act(() => usePanel.setState({ status: status({ sim: true, operator: false }) }));
  expect(box()).toBeDisabled();
  expect(screen.getByText("Another tab has control")).toBeTruthy();
  for (const name of ["Start", "Not now", "Allow"]) for (const button of screen.getAllByRole("button", { name })) expect(button).toBeDisabled();
  expect(screen.getByRole("button", { name: "Stop" })).toBeEnabled();
});

test("Space in the empty box stops an arm that the assistant moves; else it is a letter", async () => {
  start();
  await userEvent.type(box(), "a b");
  expect(box()).toHaveValue("a b");
  await userEvent.clear(box());
  const moving = status({ sim: true });
  moving.assistant.moving = "Assistant";
  act(() => usePanel.setState({ status: moving }));
  await userEvent.type(box(), " ");
  expect(agent.posts.map(({ path }) => path)).toEqual(["/api/estop"]);
  expect(box()).toHaveValue("");
  await userEvent.type(box(), "x{Escape}");
  expect(document.activeElement).not.toBe(box());
});

test("a stop that was not confirmed says at once what to do, and the row still closes", async () => {
  const why = "arm-lab did not confirm the stop. Press E-STOP.";
  await open([kept({ items: [step({ tool: "arm_stop", ok: false, came: "x", why }), step({ tool: "sim_home", ok: false, came: "x", why: "No rest pose." })] })]);
  expect(screen.getByText(why)).toBeTruthy();
  expect(screen.queryByText("No rest pose.")).toBeNull();
  await press(/Stopped the arm.*did not work/);
  expect(screen.queryByText(why)).toBeNull();
});

test("a step says what it was about, and calls a model by its name", async () => {
  useModels.setState({ rows: [{ id: "a".repeat(12), dataset: "red-cube", steps: 40_000, finished_at: null, downloaded: true, problem: null, calibration_known: true, job: null, tries: [] }] });
  await open([kept({ items: [
    step({ tool: "sim_run_model", asked: JSON.stringify({ model: "a".repeat(12), seconds: 20 }) }), step({ tool: "training_log", asked: JSON.stringify({ training: "b".repeat(12) }) }),
    step({ tool: "episodes_generate", asked: JSON.stringify({ scene: "desk", name: "far-cubes", episodes: 40, variation: "place", token: "x" }) }),
    step({ tool: "scene_save", asked: '{"name": "desk", "scene": {"objects": […' }), step({ tool: "no_such_tool", asked: '{"__proto__": "bad", "constructor": "bad"}' }),
    step({ tool: "sim_home", ok: false, came: "x", why: "The arm was stopped." }),
  ] })]);
  await press(/Moved the arm to its start.*did not work/);
  expect(screen.getByText("The arm was stopped.")).toBeTruthy();
  await press(/Ran a model/);
  expect(screen.getAllByRole("definition").map((one) => one.textContent)).toEqual([expect.stringMatching(/^red-cube · 40000 steps/), "20"]);
  await press(/Ran a model/);
  await press(/Prepared new episodes/);
  expect(screen.getAllByRole("definition").map((one) => one.textContent)).toEqual(["desk", "40", "Places and speed", "far-cubes"]);
  expect(screen.getByRole("button", { name: /Read the log/ })).toBeDisabled(); // a training without a name here
  expect(screen.getByRole("log").textContent).not.toMatch(/bbbb|no_such_tool/);
});

test("a key that was taken out of a message is told", async () => {
  await open([kept({ text: "my token is hf_***, log in" }), kept({ id: "t2", text: "What is a token?" })]);
  expect(screen.getAllByText(/A key stood in this message/)).toHaveLength(1);
});

test("a lost connection is told", () => {
  vi.useFakeTimers();
  start();
  act(() => drop());
  expect(screen.getByText("The connection to the chat is lost. Trying again…")).toBeTruthy();
  vi.useRealTimers();
});

test("what is on its way can be stopped too, but not by the second press of a double click", async () => {
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  try {
    start();
    agent.lost = ["/api/chat/message"];
    act(() => { void ask("Look at the table"); });
    act(() => tell(now({ turn: live({ text: "Look at the table" }) }))); // the agent is that fast
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
    act(() => { vi.advanceTimersByTime(600); });
    act(() => screen.getByRole("button", { name: "Stop" }).click());
    expect(posts().at(-1)).toEqual(["/stop", {}]);
  } finally { vi.useRealTimers(); }
});
test("Stop stays when the key or the installation goes away while it answers", () => {
  start(now({ setup: "no_key", turn: live() }));
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
});

test("connecting and changing the table have plain step labels", async () => {
  await open([kept({ items: [
    step({ tool: "sim_connect" }),
    step({ tool: "sim_use_scene", asked: JSON.stringify({ scene: "pencil" }) }),
  ] })]);
  expect(screen.getByText("Connected the simulated arm")).toBeTruthy();
  await press(/Changed the scene/);
  expect(screen.getByRole("definition").textContent).toBe("pencil");
});

test("the person can allow connection while the simulation is disconnected", async () => {
  start(now({ turn: live({ question: { kind: "move", tool: "sim_connect" }, items: [
    step({ tool: "sim_connect", ok: null, s: null }),
  ] }) }));
  act(() => usePanel.setState({ status: status({ sim: true, state: "DISCONNECTED" }) }));
  const asks = screen.getByRole("group", { name: "Let it move the simulated arm?" });
  await userEvent.click(within(asks).getByRole("button", { name: "Allow" }));
  expect(agent.posts.at(-1)!.body).toMatchObject({ type: "assistant_allow", args: { on: true } });
});


test("put back appears only for the latest scene change", async () => {
  await open([kept({ items: [step({ tool: "sim_try_scene", came: JSON.stringify({ undo: "first" }) }), step({ tool: "sim_use_scene", came: JSON.stringify({ undo: "second" }) })] })]);
  act(() => statusOf({ sim: true, state: "IDLE", sim_scene_undo: "second" }));
  expect(screen.getAllByRole("button", { name: "Put it back" })).toHaveLength(1);
  await press("Put it back");
  expect(agent.posts.at(-1)).toMatchObject({ path: "/api/target", body: { to: "sim", leave: null, undo: "second" } });
  act(() => statusOf({ sim: true, state: "IDLE", sim_scene_undo: null }));
  expect(screen.queryByRole("button", { name: "Put it back" })).toBeNull();
});

test("keeping a temporary scene asks for a card press", async () => {
  await open([kept({ items: [step({ tool: "scene_save", card: "k1" })] })], [
    card({ kind: "scene_change", title: "Keep it as desk", tool: "scene_save", body: { name: "desk", keep: "one", replaces: null } }),
  ]);
  expect(screen.getByRole("button", { name: "Keep it as a new scene" })).toBeTruthy();
});
