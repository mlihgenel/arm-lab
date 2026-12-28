import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import { resetChat, useChat, watchChat } from "../state/chat";
import { setPrefs, usePrefs } from "../state/prefs";
import { chatAgent, now, tell } from "../test/chat";
import { resetPanel } from "../test/panel";
import { AskAbout } from "./AskAbout";
import { Composer } from "./Composer";

let agent: ReturnType<typeof chatAgent>;
beforeEach(() => {
  localStorage.clear(); resetPanel(); resetChat();
  setPrefs({ assistant: true, side: { run: "controls" }, chat: "c1" });
  agent = chatAgent();
});
const press = () => userEvent.click(screen.getByRole("button", { name: "Ask the assistant" }));

test("it writes the question into a new chat, and the person sends it", async () => {
  location.hash = "#/training/run/r1";
  render(<AskAbout message="How did the training pencil go?" />);
  await press();
  expect(location.hash).toBe("#/operate");
  expect(useChat.getState()).toMatchObject({ chat: null, draft: "How did the training pencil go?" });
  expect(usePrefs.getState().side.operate).toBe("assistant");
  expect(agent.posts).toEqual([]);
  render(<Composer />);
  act(() => { watchChat(); tell(now()); });
  expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Message" }));
});
test("a page with the arm keeps its place", async () => {
  location.hash = "#/run/round/e1";
  render(<AskAbout message="Why?" />);
  await press();
  expect(location.hash).toBe("#/run/round/e1");
  expect(usePrefs.getState().side.run).toBe("assistant");
});
test("without the assistant there is no button", () => {
  setPrefs({ assistant: false });
  render(<AskAbout message="Why?" />);
  expect(screen.queryByRole("button")).toBeNull();
});
