import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { live as pictures } from "../api/live";
import { resetChat, useChat } from "../state/chat";
import { usePanel } from "../state/panel";
import { setPrefs, usePrefs } from "../state/prefs";
import { card, chat, chatAgent, kept, live, now, tell } from "../test/chat";
import { front, resetPanel, robot, screenWidth, status } from "../test/panel";
import { StagePage } from "./StagePage";

vi.mock("../stage/loadRenderer", () => ({ loadRenderer: async () => null }));
let agent: ReturnType<typeof chatAgent>;
beforeEach(() => {
  localStorage.clear();
  setPrefs({ views: {}, side: {}, chat: null, assistant: false });
  resetChat();
  screenWidth(1440);
  resetPanel({ sim: true, sim_scene: "cube", cameras: front });
  vi.spyOn(pictures, "camera").mockReturnValue(() => {});
  vi.spyOn(pictures, "joints").mockReturnValue(() => {});
  agent = chatAgent({ c1: chat([kept()], [card()]) });
  agent.also = (path) => ({ "/api/robot": robot, "/api/config": { sim_switch_available: true, sim_switch: null, generation: 1, mode: "run", teleop: { port: "x" } }, "/api/scenes": { scenes: [] }, "/api/datasets": { datasets: [] }, "/api/models": { models: [] }, "/api/assistant/keys": { keys: [] }, "/api/evaluations": { rounds: [], broken: [] } })[path];
});
const show = async (page: "operate" | "record" | "run" = "operate", state = now()) => {
  const view = render(<StagePage page={page} />);
  await act(async () => tell(state));
  return view;
};
const tab = (name: RegExp) => screen.getByRole("tab", { name });
const chosen = () => screen.getAllByRole("tab").find((one) => one.getAttribute("aria-selected") === "true")!.textContent;

test("Operate opens on the assistant when it is there, Record and Run on their controls", async () => {
  await show();
  expect(chosen()).toBe("Assistant");
  expect(screen.getByRole("log")).toBeTruthy();
  expect(screen.queryByText("Joints")).toBeNull();
  for (const page of ["record", "run"] as const) {
    act(() => { document.body.innerHTML = ""; });
    await show(page);
    expect(chosen()).toBe("Controls");
  }
});

test("without the assistant the controls stay what opens, and nothing asks for a message", async () => {
  await show("operate", now({ setup: "not_installed" }));
  expect(chosen()).toBe("Controls");
  expect(await screen.findByText("Joints")).toBeTruthy();
  expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  await userEvent.click(tab(/Assistant/));
  expect(screen.getByText("The assistant is not installed")).toBeTruthy();
});

test("the chosen tab is remembered for each page, and arrow keys change it", async () => {
  await show();
  tab(/Assistant/).focus();
  await userEvent.keyboard("{ArrowRight}");
  expect(chosen()).toBe("Controls");
  expect(document.activeElement).toBe(tab(/Controls/));
  expect(usePrefs.getState().side).toEqual({ operate: "controls" });
});

test("a message can be written over the controls, and leads to the chat", async () => {
  setPrefs({ side: { operate: "controls" } });
  await show();
  await userEvent.type(screen.getByRole("textbox", { name: "Message" }), "Put it away{Enter}");
  expect(agent.posts.map(({ path }) => path)).toEqual(["/api/chat/message"]);
  expect(chosen()).toBe("Assistant");
});

test("a closed panel leaves one line that opens the chat, and the dock", async () => {
  await show();
  await userEvent.click(screen.getByRole("button", { name: "Hide panel" }));
  expect(screen.queryByRole("tablist")).toBeNull();
  expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Show panel" }));
  expect(chosen()).toBe("Assistant");
  await userEvent.click(tab(/Controls/));
  await userEvent.click(screen.getByRole("button", { name: "Hide panel" }));
  await userEvent.click(screen.getByRole("button", { name: "Tell the arm what to do" }));
  expect(chosen()).toBe("Assistant");
  expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Message" }));
});

test("the controls tell that something waits in the chat", async () => {
  setPrefs({ side: { operate: "controls" }, chat: "c1" });
  await show();
  expect(await screen.findByRole("tab", { name: /Assistant.*Waiting for you/ })).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Hide panel" }));
  expect(screen.getByRole("button", { name: /Waiting for you/ })).toBeTruthy();
});

test("the question after an episode comes before the chat", async () => {
  setPrefs({ side: { record: "assistant" } });
  await show("record");
  expect(chosen()).toBe("Assistant");
  await userEvent.click(screen.getByRole("button", { name: "Hide panel" }));
  act(() => usePanel.setState({ status: status({ state: "RESETTING", job: { phase: "review", phase_token: "p1" } }) }));
  expect(chosen()).toBe("Controls");
  await userEvent.click(tab(/Assistant/)); // the person still decides
  expect(chosen()).toBe("Assistant");
  act(() => usePanel.setState({ status: status({ state: "RESETTING", job: { phase: "review", phase_token: "p2" } }) }));
  expect(chosen()).toBe("Controls");
});

test("a new chat and the earlier ones are reached from the tab", async () => {
  setPrefs({ chat: "c1" });
  await show();
  expect(await screen.findByText("It is in the tray.")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "New chat" }));
  expect(screen.getByText("What should the arm do?")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Earlier chats" }));
  const list = screen.getByRole("dialog", { name: "Earlier chats" });
  await userEvent.click(await within(list).findByRole("button", { name: /^Put the cube/ }));
  expect(await screen.findByText("It is in the tray.")).toBeTruthy();
  expect(screen.queryByRole("dialog")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Earlier chats" }));
  await userEvent.click(await screen.findByRole("button", { name: /^Delete “Put the cube/ }));
  expect(agent.posts).toEqual([]); // it asks first
  await userEvent.click(screen.getByRole("button", { name: "Delete" }));
  expect(agent.posts.map(({ path }) => path)).toEqual(["/api/chat/c1/delete"]);
  expect(useChat.getState().chat).toBeNull();
});

test("while it answers, the closed panel keeps its Stop, also in the tab that only looks", async () => {
  await show("operate", now({ turn: live() }));
  await userEvent.click(screen.getByRole("button", { name: "Hide panel" }));
  resetPanel({ sim: true, sim_scene: "cube", cameras: front, operator: false });
  await userEvent.click(screen.getByRole("button", { name: "Stop the assistant" }));
  expect(agent.posts.map(({ path }) => path)).toEqual(["/api/chat/stop"]);
  await act(async () => tell(now()));
  expect(screen.queryByRole("button", { name: "Stop the assistant" })).toBeNull();
});
