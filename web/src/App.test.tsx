import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";
import { usePanel } from "./state/panel";
import { ack, json, resetPanel, robot, screenWidth, status } from "./test/panel";

vi.mock("./stage/loadRenderer", () => ({ loadRenderer: async () => null }));
vi.mock("./api/live", () => ({ live: { camera: () => () => {}, joints: () => () => {} } }));
let fetch: ReturnType<typeof vi.fn>;
const stops = () => fetch.mock.calls.filter(([path]) => path === "/api/estop").length;

beforeEach(() => {
  location.hash = "";
  screenWidth(1366);
  resetPanel();
  fetch = vi.fn(async (path: string) => (path === "/api/estop" ? ack("estop") : json(path === "/api/robot" ? robot : { ok: true, runs: [], models: [], datasets: [], rounds: [], broken: [] })));
  vi.stubGlobal("fetch", fetch);
});
async function open(hash: string) {
  await act(async () => { location.hash = hash; window.dispatchEvent(new HashChangeEvent("hashchange")); });
}

test("Space is an emergency stop on every page", async () => {
  render(<App />);
  const pages = ["home", "operate", "record", "run", "datasets", "training", "scenes", "activity", "diagnostics", "settings"];
  for (const [index, page] of pages.entries()) {
    await open(`#/${page}`);
    await userEvent.keyboard(" ");
    expect(stops(), page).toBe(index + 1);
    await waitFor(() => expect(usePanel.getState().estop).toBe("confirmed"));
  }
});

test("Space on a focused button stops the arm once and does not press the button", async () => {
  render(<App />);
  const control = screen.getByRole("button", { name: /You have control/ });
  control.focus();
  await userEvent.keyboard(" ");
  expect(stops()).toBe(1);
  expect(control.getAttribute("aria-expanded")).toBe("false");
  screen.getAllByRole("button", { name: /E-STOP|Stopped/ })[0]!.focus();
  await waitFor(() => expect(usePanel.getState().estop).toBe("confirmed"));
  await userEvent.keyboard(" ");
  expect(stops()).toBe(2);
});

test("Space types in a text field", async () => {
  render(<><App /><input aria-label="name" /></>);
  await userEvent.type(screen.getByLabelText("name"), "a b");
  expect((screen.getByLabelText("name") as HTMLInputElement).value).toBe("a b");
  expect(stops()).toBe(0);
});

test("an open Dialog contains an emergency stop button, and Space calls estop once", async () => {
  render(<App />);
  await userEvent.click(screen.getByRole("button", { name: "Current panel" }));
  const dialog = screen.getByRole("dialog");
  expect(dialog.textContent).toContain("This reloads the page and stops the arm.");
  expect(within(dialog).getByRole("button", { name: "E-STOP" })).toBeTruthy();
  await userEvent.keyboard(" ");
  expect(stops()).toBe(1);
});

test("E-STOP stays enabled while the link is lost", async () => {
  render(<App />);
  act(() => usePanel.setState({ link: "lost" }));
  expect(screen.getAllByText(/Connection lost/).length).toBeGreaterThan(0);
  await userEvent.click(screen.getByRole("button", { name: "E-STOP" }));
  expect(stops()).toBe(1);
});

test("an emergency stop that is not confirmed says what to do and stays on screen", async () => {
  fetch.mockImplementation(async () => json({ type: "error", cmd: "estop", code: "internal", message: "The arm did not answer." }));
  render(<App />);
  await userEvent.click(screen.getByRole("button", { name: "E-STOP" }));
  expect(await screen.findByText(/Not confirmed: press again or cut the power/)).toBeTruthy();
  expect(screen.getByText(/The arm did not answer/)).toBeTruthy();
  fetch.mockImplementation(async () => ack("estop"));
  await userEvent.keyboard(" ");
  await waitFor(() => expect(screen.queryByText(/The arm did not answer/)).toBeNull());
});

test("a tab without control can take it when it is free", async () => {
  resetPanel({ operator: false, control_free: true });
  render(<App />);
  await userEvent.click(screen.getByRole("button", { name: "Take control" }));
  expect(fetch.mock.calls.map(([path]) => path)).toContain("/api/session/take");
  act(() => usePanel.setState({ status: status({ operator: false, control_free: false }) }));
  expect(screen.queryByRole("button", { name: "Take control" })).toBeNull();
  expect(screen.getByText("Another tab has control")).toBeTruthy();
});

test("a latched emergency stop can be unlocked only by the tab in control", async () => {
  resetPanel({ state: "ESTOP", operator: false });
  const other = fetch.getMockImplementation() as (path: string) => Promise<Response>;
  fetch.mockImplementation(async (path: string) => (path === "/api/cmd" ? ack("estop_reset") : other(path)));
  render(<App />);
  expect(screen.getByRole("button", { name: "Unlock" })).toHaveProperty("disabled", true);
  act(() => usePanel.setState({ status: status({ state: "ESTOP" }) }));
  await userEvent.click(screen.getByRole("button", { name: "Unlock" }));
  const sent = fetch.mock.calls.find(([path]) => path === "/api/cmd")!;
  expect(JSON.parse(sent[1].body)).toMatchObject({ type: "estop_reset", v: 1 });
});

test("a refused tab shows how to open the panel again", () => {
  usePanel.setState({ access: "refused" });
  render(<App />);
  expect(screen.getByText(/armlab panel/)).toBeTruthy();
  expect(screen.getByText(/cannot stop the arm/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "E-STOP" })).toBeNull();
});

test("a missing chunk offers a reload", () => {
  render(<App />);
  act(() => { window.dispatchEvent(new Event("vite:preloadError", { cancelable: true })); });
  expect(screen.getByText(/The panel was updated/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Reload" })).toBeTruthy();
});

test("an old address is replaced by the new one", async () => {
  render(<App />);
  await open("#/simulation");
  expect(location.hash).toBe("#/operate");
  expect(screen.getByRole("heading", { level: 1, name: "Operate" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Operate" }).getAttribute("aria-current")).toBe("page");
});
