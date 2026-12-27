import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { json, resetPanel } from "../../test/panel";
import { settings } from "../../test/settings";
import { Settings } from "./Settings";

const key = "armlab_mocksecret";
const posts: unknown[] = [];
beforeEach(() => {
  resetPanel();
  posts.length = 0;
  vi.stubGlobal("fetch", vi.fn(async (path: string, init: RequestInit) => {
    if (init.method === "POST") {
      posts.push([path, JSON.parse(init.body as string)]);
      return json({ id: "two", key, ok: true });
    }
    if (path === "/api/assistant/keys") return json({ keys: [{ id: "one", name: "Home", access: "look", last_used: null }] });
    return json(settings());
  }));
});

test("only the open page holds the key and the three connection recipes", async () => {
  const user = userEvent.setup();
  const view = render(<Settings open="assistant" />);
  await user.type(await screen.findByLabelText("Key name"), "Office");
  await user.click(screen.getByRole("radio", { name: "Look and act" }));
  await user.click(screen.getByRole("button", { name: "Make a key" }));
  expect(posts).toEqual([["/api/assistant/keys", { name: "Office", access: "act" }]]);
  const from = 'uvx --from "git+https://github.com/mlihgenel/arm-lab#subdirectory=mcp-bridge" arm-lab-mcp';
  expect(await screen.findByText(`claude mcp add arm-lab --scope user -e ARMLAB_KEY=${key} -e ARMLAB_URL=${location.origin} -- ${from}`)).toBeTruthy();
  await user.click(screen.getByRole("radio", { name: "Codex" }));
  expect(screen.getByText(`codex mcp add arm-lab --env ARMLAB_KEY=${key} --env ARMLAB_URL=${location.origin} -- ${from}`)).toBeTruthy();
  await user.click(screen.getByRole("radio", { name: "Claude Desktop" }));
  const config = JSON.parse(screen.getByText(/mcpServers/, { selector: "code" }).textContent!);
  expect(config.mcpServers["arm-lab"].env).toEqual({ ARMLAB_KEY: key, ARMLAB_URL: location.origin });
  expect(JSON.stringify(localStorage)).not.toContain(key);
  view.rerender(<Settings open="general" />);
  view.rerender(<Settings open="assistant" />);
  await screen.findByText("Home", { selector: "strong" });
  expect(document.body.textContent).not.toContain(key);
});

test("what the provider may receive stands there before a key is made", async () => {
  const user = userEvent.setup();
  render(<Settings open="assistant" />);
  await screen.findByLabelText("Key name");
  for (const word of [/names and tasks of datasets/, /training logs/, /costs/, /notes of tries/, /pictures of simulated scenes/])
    expect(document.body.textContent).toMatch(word);
  await user.click(screen.getByRole("radio", { name: "Look and act" }));
  expect(document.body.textContent).toMatch(/leave suggestions/);
});

test("a released agent gets the bridge of its own version", async () => {
  resetPanel({ versions: { agent: "0.3.0" } });
  const user = userEvent.setup();
  render(<Settings open="assistant" />);
  await user.type(await screen.findByLabelText("Key name"), "Office");
  await user.click(screen.getByRole("button", { name: "Make a key" }));
  expect(await screen.findByText(/arm-lab@v0\.3\.0#subdirectory=mcp-bridge/)).toBeTruthy();
  await user.click(screen.getByRole("radio", { name: "Codex" }));
  expect(screen.getByText(/tool_timeout_sec = 330/)).toBeTruthy();
});

test("a viewer cannot change keys, an operator must confirm deletion", async () => {
  resetPanel({ operator: false });
  const user = userEvent.setup();
  const view = render(<Settings open="assistant" />);
  const remove = () => screen.findByRole("button", { name: "Delete" });
  expect(await remove()).toBeDisabled();
  expect(screen.getByLabelText("Key name")).toBeDisabled();
  view.unmount();
  resetPanel();
  render(<Settings open="assistant" />);
  await user.click(await remove());
  expect(posts).toEqual([]);
  await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
  expect(posts).toEqual([["/api/assistant/keys/one/delete", {}]]);
});

test("losing control clears the recipe even when control returns", async () => {
  const user = userEvent.setup();
  render(<Settings open="assistant" />);
  await user.type(await screen.findByLabelText("Key name"), "Temporary");
  await user.click(screen.getByRole("button", { name: "Make a key" }));
  await screen.findByText(/claude mcp add/);
  act(() => resetPanel({ operator: false }));
  expect(document.body.textContent).not.toContain(key);
  act(() => resetPanel());
  expect(document.body.textContent).not.toContain(key);
});
