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
    if (path === "/api/chat") return json({ error: "no chat" }, 404);
    if (path === "/api/assistant/keys") return json({ keys: [{ id: "one", name: "Home", access: "look", pictures: false, last_used: null }] });
    return json(settings());
  }));
});

test("only the open page holds the key and the three connection recipes", async () => {
  const user = userEvent.setup();
  const view = render(<Settings open="assistant" />);
  await user.type(await screen.findByLabelText("Key name"), "Office");
  await user.click(screen.getByRole("radio", { name: "Look and act" }));
  await user.click(screen.getByRole("button", { name: "Make a key" }));
  expect(posts).toEqual([["/api/assistant/keys", { name: "Office", access: "act", pictures: false }]]);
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
  expect(document.body.textContent).toContain(
    "Up to 8 pictures of an episode at a time go to the company behind the app, such as Anthropic or OpenAI. They show whatever the camera saw, also people and the room.",
  );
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
  expect(screen.getByRole("checkbox", { name: /Let it see pictures of recordings/ })).toBeDisabled();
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

test("pictures of recordings defaults to off when making a key", async () => {
  const user = userEvent.setup();
  render(<Settings open="assistant" />);
  await user.type(await screen.findByLabelText("Key name"), "Desk");
  expect(screen.getByRole("checkbox", { name: /Let it see pictures of recordings/ })).not.toBeChecked();
  await user.click(screen.getByRole("button", { name: "Make a key" }));
  expect(posts).toEqual([["/api/assistant/keys", { name: "Desk", access: "look", pictures: false }]]);
});

test("allowing pictures sends true and resets to off for the next key", async () => {
  const user = userEvent.setup();
  render(<Settings open="assistant" />);
  await user.type(await screen.findByLabelText("Key name"), "Review");
  const checkbox = screen.getByRole("checkbox", { name: /Let it see pictures of recordings/ });
  await user.click(checkbox);
  expect(checkbox).toBeChecked();
  await user.click(screen.getByRole("button", { name: "Make a key" }));
  expect(posts).toEqual([["/api/assistant/keys", { name: "Review", access: "look", pictures: true }]]);
  await user.click(await screen.findByRole("button", { name: "Hide key" }));
  const nextCheckbox = await screen.findByRole("checkbox", { name: /Let it see pictures of recordings/ });
  expect(nextCheckbox).not.toBeChecked();
  await user.type(screen.getByLabelText("Key name"), "Second");
  await user.click(screen.getByRole("button", { name: "Make a key" }));
  expect(posts).toEqual([
    ["/api/assistant/keys", { name: "Review", access: "look", pictures: true }],
    ["/api/assistant/keys", { name: "Second", access: "look", pictures: false }],
  ]);
});

test("key list marks only keys that may see pictures", async () => {
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    if (path === "/api/chat") return json({ error: "no chat" }, 404);
    if (path === "/api/assistant/keys") {
      return json({
        keys: [
          { id: "one", name: "Plain", access: "look", pictures: false, last_used: null },
          { id: "two", name: "Viewer", access: "act", pictures: true, last_used: null },
        ],
      });
    }
    return json(settings());
  }));
  render(<Settings open="assistant" />);
  const plain = (await screen.findByText("Plain", { selector: "strong" })).closest("li")!;
  const viewer = (await screen.findByText("Viewer", { selector: "strong" })).closest("li")!;
  expect(plain.textContent).not.toContain("sees pictures");
  expect(viewer.textContent).toContain("· sees pictures");
});
