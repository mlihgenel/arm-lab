import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";
import { resetConfig } from "./state/config";
import { useJobs } from "./state/jobs";
import { usePanel } from "./state/panel";
import { setSetup, useSetup } from "./state/setup";
import { setTheme } from "./state/theme";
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
/** A system whose own look can change while the panel is open. */
function darkSystem() {
  let dark = true;
  const tell = new Set<() => void>();
  const widths = globalThis.matchMedia;
  vi.stubGlobal("matchMedia", (query: string) => (query.includes("prefers-color-scheme") ? {
    get matches() { return dark; }, addEventListener: (_: string, one: () => void) => tell.add(one), removeEventListener: (_: string, one: () => void) => tell.delete(one),
  } : widths(query)));
  return { system: (next: boolean) => { dark = next; tell.forEach((one) => one()); } };
}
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
  usePanel.setState({ status: status({ state: "IDLE" }) });
  render(<App />);
  await userEvent.click(screen.getByRole("button", { name: "Disconnect" }));
  const dialog = screen.getByRole("dialog");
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

const mode = (over: object) => act(async () => usePanel.setState({ status: status(over as never) }));
test("while the arms are set up, every address shows the setup, and Space still stops", async () => {
  render(<App />);
  await open("#/datasets");
  await mode({ mode: "setup", generation: 2, message: "Setup mode: no arm is connected." });
  expect(await screen.findByRole("heading", { name: "Set up a device" })).toBeTruthy();
  expect(screen.queryByRole("navigation", { name: "Pages" })).toBeNull();
  expect(screen.queryByText(/Setup mode/)).toBeNull(); // the page says it
  expect(document.title).toMatch(/^Set up a device/);
  await userEvent.keyboard(" ");
  expect(stops()).toBe(1);
});
test("after a save Home says what is next; after leaving, the page from before", async () => {
  render(<App />);
  await open("#/datasets");
  await mode({ mode: "setup", generation: 2 });
  act(() => setSetup({ exit: "cancel", rerun: true, leavable: true }));
  await mode({ generation: 3 });
  expect(location.hash).toBe("#/datasets");
  expect(screen.getByRole("navigation", { name: "Pages" })).toBeTruthy();
  await mode({ mode: "setup", generation: 4 });
  act(() => setSetup({ saving: true, rerun: true })); // the agent changed before its answer came
  await mode({ generation: 5 });
  expect(location.hash).toBe("#/home");
  expect(screen.getByText(/The device was saved/)).toBeTruthy();
  expect(useSetup.getState()).toMatchObject({ generation: null, saving: false });
});
test("a setup that was opened from its own address leads to Home when it is left", async () => {
  render(<App />);
  await open("#/setup/leader");
  await mode({ mode: "setup", generation: 2 });
  act(() => setSetup({ exit: "cancel", leavable: true }));
  await mode({ generation: 3 });
  expect(location.hash).toBe("#/home");
});
test("the setup has an address of its own, but no place among the pages", async () => {
  render(<App />);
  await open("#/setup");
  expect(await screen.findByRole("button", { name: "Run setup again" })).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Set up a device" })).toBeNull();
});

test("a job that ends while another page is open is told there", async () => {
  await open("#/settings");
  render(<App />);
  const row = { id: "j1", kind: "merge_datasets", dataset: "both", progress: null, phase: null, message: null };
  act(() => useJobs.setState({ jobsLoaded: true, jobs: [{ ...row, state: "running" }] }));
  act(() => useJobs.setState({ jobsLoaded: true, jobs: [{ ...row, state: "done" }] }));
  expect(await screen.findByText("Merge datasets finished: both")).toBeTruthy();
});

test("the title of the tab names the device, and shows a recording from another tab", async () => {
  fetch.mockImplementation(async (path: string) => json(path === "/api/robot" ? robot : path === "/api/config" ? { generation: 1, name: "bench", host: "orin" } : { ok: true, runs: [], models: [], datasets: [], rounds: [], broken: [] }));
  resetConfig();
  render(<App />);
  await waitFor(() => expect(document.title).toBe("arm-lab · bench @ orin")); // Home is the panel itself
  await open("#/datasets");
  await waitFor(() => expect(document.title).toBe("Datasets · bench @ orin · arm-lab"));
  expect(within(screen.getByRole("navigation", { name: "Pages" })).getByText("bench").title).toBe("bench @ orin");
  act(() => usePanel.setState({ status: status({ state: "RECORDING", job: { dataset: "x" } }) }));
  expect(document.title).toBe("● REC · Datasets · bench @ orin · arm-lab");
  act(() => usePanel.setState({ link: "lost" })); // nobody knows now
  expect(document.title).toBe("Datasets · bench @ orin · arm-lab");
});

test("one button in the top bar changes between light and dark on every page", async () => {
  localStorage.clear();
  delete document.documentElement.dataset.theme; // as the system has it: light here
  render(<App />);
  for (const page of ["home", "operate", "settings"]) {
    await open(`#/${page}`);
    await userEvent.click(screen.getByRole("button", { name: "Dark theme" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(localStorage.getItem("armlab.theme")).toBe("dark");
    await userEvent.click(screen.getByRole("button", { name: "Light theme" }));
    expect(document.documentElement.dataset.theme).toBe("light");
  }
  act(() => setTheme("auto"));
});

test("on a dark system the button offers the light theme, and follows the system", () => {
  const { system } = darkSystem();
  render(<App />);
  expect(screen.getByRole("button", { name: "Light theme" })).toBeTruthy();
  act(() => system(false));
  expect(screen.getByRole("button", { name: "Dark theme" })).toBeTruthy();
});

test("the menu begins with the logo, and its arm fits the theme", async () => {
  delete document.documentElement.dataset.theme;
  render(<App />);
  const logo = within(screen.getByRole("navigation", { name: "Pages" })).getByRole("img", { name: "arm-lab" });
  const picture = () => logo.querySelector("img")!.getAttribute("src");
  expect(picture()).toContain("arm-light");
  await userEvent.click(screen.getByRole("button", { name: "Dark theme" }));
  expect(picture()).toContain("arm-dark");
  act(() => setTheme("auto"));
});

test("nothing leads away to the old panel", () => {
  render(<App />);
  expect(screen.queryByRole("button", { name: /current panel/i })).toBeNull();
});

test("the page that is open is in sight in the menu", async () => {
  const seen = vi.fn();
  Element.prototype.scrollIntoView = seen;
  render(<App />);
  await open("#/settings");
  expect(seen.mock.contexts).toContain(within(screen.getByRole("navigation", { name: "Pages" })).getByRole("link", { name: "Settings" }));
});
