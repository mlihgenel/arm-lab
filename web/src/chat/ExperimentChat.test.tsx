import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import { openChat, resetChat, useChat, watchChat, type ChatNow } from "../state/chat";
import { resetExperiments, watchExperiments, type Experiment } from "../state/experiments";
import { usePanel } from "../state/panel";
import { usePrefs } from "../state/prefs";
import { card, chat, chatAgent, kept, live, now, step, tell } from "../test/chat";
import { experiment } from "../test/experiment";
import { resetPanel } from "../test/panel";
import { Assistant } from "./Assistant";
import { ChatList } from "./ChatList";

const wake = (told: string, id = "e1") => `[arm-lab: something happened in experiment ${id}: ${told}.] Read it with experiment_read and go on: begin the next step, or end it.`;
const plan = (over = {}) => card({
  kind: "experiment", title: "Run an experiment", tool: "experiment_propose",
  body: { goal: "Put the red cube in the tray", scene: "red-cube-tray", places: 20, wanted: 16, episodes: 500, trainings: 3, usd: 2, days: 7, scene_id: "s1", gripper_turn: 270 }, ...over,
});
let agent: ReturnType<typeof chatAgent>;
let one: Experiment;
beforeEach(() => {
  localStorage.clear(); usePrefs.setState({ chat: null }); resetChat(); resetExperiments(); resetPanel({ sim: true });
  usePanel.setState({ notices: [] });
  location.hash = "#/operate";
  one = experiment();
});
const start = (state: ChatNow = now(), chats: Parameters<typeof chatAgent>[0] = {}) => {
  agent = chatAgent(chats);
  agent.also = (path) => path === "/api/experiments" ? { experiments: [one], unreadable: [] } : path.startsWith("/api/experiments/") ? { ok: true, experiment: one } : undefined;
  render(<Assistant />);
  act(() => { watchChat(); tell(state); });
};
const open = async (turns: Parameters<typeof chat>[0], cards: Parameters<typeof chat>[1] = []) => { start(now(), { c1: chat(turns, cards) }); await act(() => openChat("c1")); };

test("the card of an experiment says all a person agrees to with one press", async () => {
  await open([kept({ items: [step({ tool: "experiment_propose", card: "k1" })] })], [plan()]);
  const shown = screen.getByRole("group", { name: "Run an experiment" });
  expect(within(shown).getAllByRole("term").map((name) => `${name.textContent}: ${name.nextSibling!.textContent}`)).toEqual([
    "What you want: Put the red cube in the tray", "Goal: works at 16 of 20 places", "Scene: red-cube-tray", "Gripper: turned 270°",
    "At most: 500 episodes, 3 trainings", "Its answers: up to $2.00", "Ends after: 7 days",
  ]);
  expect(shown.textContent).toContain("Before each training it shows you the price and waits.");
  await userEvent.click(within(shown).getByRole("button", { name: "Start the experiment" }));
  expect(agent.posts.at(-1)).toEqual({ path: "/api/chat/c1/cards/k1", body: { outcome: "started" } });
  expect(await within(shown).findByRole("link", { name: "Open the experiment" })).toHaveAttribute("href", "#/training/experiments");
});
test("one episode, one training and one day are told as one", async () => {
  await open([kept({ items: [step({ card: "k1" })] })], [plan({ body: { goal: "x", scene: "s", places: 20, wanted: 20, episodes: 1, trainings: 1, usd: 0.5, days: 1, gripper_turn: 0 } })]);
  const shown = screen.getByRole("group", { name: "Run an experiment" }).textContent;
  expect(shown).toContain("1 episode, 1 training");
  expect(shown).toContain("1 day");
  expect(shown).toContain("not turned");
});

test("what woke the assistant is a quiet line and not a message of the person", async () => {
  await open([kept({ text: wake("step 5 done, step 6 failed") })]);
  const line = screen.getByText("Experiment: step 5 is done, step 6 did not work");
  expect(line).toBeTruthy();
  expect(screen.queryByText(/arm-lab: something/)).toBeNull();
  expect(screen.queryByText("You:")).toBeNull();
  expect(screen.getByRole("link", { name: "Open the experiment" })).toHaveAttribute("href", "#/training/experiments/e1");
});
test("each thing that wakes it has plain words", async () => {
  for (const [told, says] of [
    ["a person started it", "you started it"], ["a person lets it go on", "you let it go on"], ["step 2 declined", "you said not now to step 2"],
    ["you neither began a step nor ended it", "it was asked to go on"], ["its last test is over. Write what was learned with experiment_note and begin nothing", "the last test is over"],
  ]) {
    resetChat();
    await open([kept({ text: wake(told!) })]);
    expect(screen.getAllByText(`Experiment: ${says}`).length, told).toBeGreaterThan(0);
  }
});
test("a message that only mentions an experiment stays a message", async () => {
  await open([kept({ text: "What about [arm-lab: something happened in experiment e1: step 5 done.]?" })]);
  expect(screen.getByText(/What about/)).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Open the experiment" })).toBeNull();
});

test("a paused experiment can go on or end from its chat", async () => {
  one = experiment({ state: "paused", paused: "errors" });
  await open([kept({ text: wake("step 9 failed") })]);
  const shown = await screen.findByRole("group", { name: "Three steps in a row did not work" });
  expect(within(shown).getByRole("link", { name: "Open it" })).toHaveAttribute("href", "#/training/experiments/e1");
  expect(within(shown).getByRole("button", { name: "End it" })).toBeEnabled();
  one = experiment();
  await userEvent.click(within(shown).getByRole("button", { name: "Go on" }));
  expect(agent.posts.at(-1)!.path).toBe("/api/experiments/e1/go_on");
  await waitFor(() => expect(screen.queryByRole("group", { name: "Three steps in a row did not work" })).toBeNull());
});
test("an experiment that goes on shows no box in the chat", async () => {
  await open([kept({ text: wake("step 5 done") })]);
  await waitFor(() => expect(agent.read).toContain("/api/experiments/e1"));
  expect(screen.queryByRole("button", { name: "Go on" })).toBeNull();
});

const woken = (over = {}) => now({ turn: live({ chat: "c2", id: "t2", text: wake("step 1 done"), experiment: "e1", ...over }) });
test("the next chat of the same experiment follows by itself", async () => {
  await open([kept({ text: wake("a person started it") })]);
  act(() => tell(woken()));
  expect(useChat.getState().chat).toBe("c2");
});
test("the chat where the plan was started is followed too", async () => {
  await open([kept({ items: [step({ card: "k1" })] })], [plan({ outcome: "started" })]);
  act(() => tell(woken()));
  expect(useChat.getState().chat).toBe("c2");
});
test("a person who writes, or reads about something else, is left where they are", async () => {
  await open([kept({ text: wake("a person started it") })]);
  act(() => useChat.setState({ draft: "wait, I" }));
  act(() => tell(woken()));
  expect(useChat.getState().chat).toBe("c1");
  resetChat();
  await open([kept({ text: "How is the weather?" })]);
  act(() => tell(woken()));
  expect(useChat.getState().chat).toBe("c1");
});
test("a chat with a card that waits is not left", async () => {
  await open([kept({ text: wake("step 1 done"), items: [step({ card: "k2" })] })], [card({ id: "k2", kind: "training" })]);
  act(() => tell(woken()));
  expect(useChat.getState().chat).toBe("c1");
});

test("the list of chats names the news of an experiment in plain words", async () => {
  chatAgent({ c1: chat([kept({ text: "Put the cube away" })]), c2: { ...chat([], [], "c2"), title: "[arm-lab: something happened in experiment e1: step 5 done…" } });
  render(<ChatList onClose={() => { /* stays */ }} />);
  expect(await screen.findByRole("button", { name: /^News of an experiment/ })).toBeTruthy();
  expect(screen.queryByText(/arm-lab: something/)).toBeNull();
});

const notices = () => usePanel.getState().notices.map(({ text }) => text);
test("a person hears on every page that an experiment waits, paused or ended", async () => {
  start();
  const stop = watchExperiments();
  await act(async () => { await Promise.resolve(); });
  await waitFor(() => expect(agent.read).toContain("/api/experiments"));
  expect(notices()).toEqual([]);
  for (const [over, says] of [
    [{ state: "waiting_person" }, "waits for you"], [{ state: "paused", paused: "limit" }, "paused"], [{ state: "ended", end: "reached" }, "reached its goal"], [{ state: "ended", end: "not_reached" }, "did not reach its goal"],
  ] as const) {
    one = experiment(over);
    await act(async () => { document.dispatchEvent(new Event("visibilitychange")); await new Promise((done) => setTimeout(done, 20)); });
    expect(notices(), says).toHaveLength(1); // the news of before is no longer so
    expect(notices()[0]).toContain(says);
    expect(notices()[0]).toContain("Put the red cube in the tray");
  }
  stop();
});
test("what the person did there needs no message, nor what is open", async () => {
  one = experiment({ state: "waiting_person" });
  location.hash = "#/training/experiments/e1";
  start();
  const stop = watchExperiments();
  await waitFor(() => expect(agent.read).toContain("/api/experiments"));
  expect(notices()).toEqual([]);
  location.hash = "#/operate";
  one = experiment({ state: "paused", paused: "stopped" });
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")); await new Promise((done) => setTimeout(done, 20)); });
  one = experiment({ state: "ended", end: "stopped" });
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")); await new Promise((done) => setTimeout(done, 20)); });
  expect(notices()).toEqual([]);
  stop();
});
test("one that waits already when the panel opens is told, one that ended long ago is not", async () => {
  one = experiment({ state: "waiting_person" });
  start();
  const stop = watchExperiments();
  await waitFor(() => expect(notices()).toHaveLength(1));
  stop();
  usePanel.setState({ notices: [] }); resetExperiments();
  one = experiment({ state: "ended", end: "reached" });
  const again = watchExperiments();
  await act(async () => { await new Promise((done) => setTimeout(done, 20)); });
  expect(notices()).toEqual([]);
  again();
});
