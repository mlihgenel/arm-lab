import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import { resetChat } from "../../state/chat";
import { usePanel } from "../../state/panel";
import { chatAgent, live, now } from "../../test/chat";
import { resetPanel, status } from "../../test/panel";
import { PanelAssistant } from "./PanelAssistant";

let agent: ReturnType<typeof chatAgent>;
let state = now();
beforeEach(() => {
  resetPanel(); resetChat();
  state = now();
  agent = chatAgent();
  agent.also = (path) => (path === "/api/chat" || path === "/api/chat/settings" ? { ok: true, ...state } : undefined);
});
const show = async () => { await act(async () => { render(<PanelAssistant />); }); };

test("the limit of a month is saved, and what was used stands beside it", async () => {
  await show();
  expect(screen.getByText(/\$0\.16 used this month, by the prices of 2026-12-10/)).toBeTruthy();
  const limit = screen.getByRole("textbox", { name: "Most it may cost a month" });
  expect(limit).toHaveValue("10");
  await userEvent.clear(limit);
  await userEvent.type(limit, "0");
  expect(screen.getByText("Enter an amount from 1 to 500.")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  await userEvent.clear(limit);
  await userEvent.type(limit, "12.5");
  state = now({ month: { ...now().month, limit: 12.5 } });
  await userEvent.click(screen.getByRole("button", { name: "Save" }));
  expect(agent.posts).toEqual([{ path: "/api/chat/settings", body: { monthly_usd: 12.5 } }]);
  expect(limit).toHaveValue("12.5");
  expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
});
test("the model and the pictures are changed at once", async () => {
  await show();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Model for new chats" }), "claude-sonnet-5-6");
  await userEvent.click(screen.getByRole("checkbox", { name: /Let it see pictures of recordings/ }));
  expect(agent.posts.map(({ body }) => body)).toEqual([{ model: "claude-sonnet-5-6" }, { pictures: true }]);
});
test("a refusal is told, and pictures cannot be changed while the assistant answers", async () => {
  await show();
  agent.refuse["/api/chat/settings"] = { code: "busy", error: "The settings are being saved. Try again." };
  await userEvent.selectOptions(screen.getByRole("combobox"), "claude-sonnet-5-6");
  expect(screen.getByRole("alert").textContent).toContain("The settings are being saved.");
  state = now({ turn: live() });
  resetChat();
  await show();
  expect(screen.getAllByRole("checkbox").at(-1)).toBeDisabled();
});
test("without control everything can be read and nothing changed", async () => {
  usePanel.setState({ status: status({ operator: false }) });
  await show();
  for (const role of ["textbox", "combobox", "checkbox", "button"] as const) expect(screen.getByRole(role)).toBeDisabled();
});
test("when it is not installed there is only how to install it", async () => {
  state = now({ setup: "not_installed" });
  await show();
  expect(screen.getByText("armlab assistant setup")).toBeTruthy();
  expect(screen.queryByRole("combobox")).toBeNull();
});
