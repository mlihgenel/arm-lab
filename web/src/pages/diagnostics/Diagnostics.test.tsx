import { act, cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { resetConfig } from "../../state/config";
import { resetDoctor } from "../../state/doctor";
import { addRoundTrip, resetMeasure } from "../../state/measure";
import { resetEvents, watchEvents, watchMeasure } from "../../state/events";
import { notify, usePanel } from "../../state/panel";
import { ack, front, json, resetPanel, robot, status } from "../../test/panel";
import Diagnostics from "./Diagnostics";

const config = {
  mode: "run", generation: 1, host: "bench-pc", robot: { id: "f", port: "/dev/ttyACM0" }, teleop: { id: "l", port: "mock://leader" }, cameras: { front: { width: 640, height: 480, fps: 30, path: "/dev/video0" } },
  loop: { teleop_hz: 60, record_hz: 30 }, temperature_c: { warn: 65, stop: 70 }, voltage_v: { follower: { warn: 11, stop: 10.5 }, leader: { warn: 4.6, stop: 4.3 } },
};
const good = {
  voltage_v: { follower: 12.1, leader: 5 }, temp_c: { follower: { pan: 31, jaw: 40 } }, cameras: front, ports: { follower: true },
  health_samples: { follower: { age_ms: 1200, suspect_joints: [], live: true }, leader: { age_ms: 4000, suspect_joints: [], live: true } }, calibration: { follower: { id: "f", match: true, sha256: "abc", diff: {} } },
  host: { cpu_agent_pct: 22, cpu_total_pct: null, cpu_cores: 8, temp_c: null, disk_free_gb: 38 }, versions: { agent: "0.9", lerobot: null }, metrics: { estop_latency_ms: 4 }, clients: 1,
};
const wrong = { ...good, calibration: { follower: { id: "f", match: false, sha256: "abc", diff: { pan: { homing_offset: [10, 20] } } } } };
let posts: { path: string; body: unknown }[], doctor: unknown, offs: (() => void)[];
beforeEach(() => {
  resetPanel(good as never); resetConfig(); resetDoctor(); resetEvents(); resetMeasure(); posts = [];
  offs = [watchMeasure(), watchEvents()];
  doctor = { report: null, age_s: null, retry_after_s: 0, error: null };
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    if (options?.method === "POST") { posts.push({ path, body: options.body && JSON.parse(options.body as string) }); return path === "/api/cmd" ? ack("x") : json(doctor); }
    return json(path === "/api/config" ? config : path === "/api/robot" ? robot : doctor);
  }));
});
afterEach(() => { cleanup(); offs.forEach((off) => off()); });
const say = (over: object) => act(() => usePanel.setState({ status: status(over as never) }));
const press = (name: string | RegExp) => userEvent.click(screen.getByRole("button", { name }));

test("one sentence when all is well, and the arms with their limits", async () => {
  render(<Diagnostics />);
  expect(await screen.findByText("Everything measured is fine.")).toBeTruthy();
  expect(screen.getAllByRole("figure", { name: "Supply" })).toHaveLength(2);
  expect(screen.getByText("Warns at 11 V, stops at 10.5 V")).toBeTruthy();
  expect(screen.getByText("Shoulder pan").parentElement!.textContent).toContain("31");
  expect(screen.getByText("Measured 1.2 s ago")).toBeTruthy();
  expect(screen.getByText(/plugged in/)).toBeTruthy();
  expect(screen.getByText(/simulated/)).toBeTruthy(); // the port of the leader
});
test("a problem has one way to go on, and its part is marked", async () => {
  render(<Diagnostics open="loop" />);
  await screen.findByText("Everything measured is fine.");
  say({ ...good, cameras: { front: { ...front.front, problem: "No frames for 1 s" } }, camera: { problem: "No frames for 1 s" } });
  const alert = await screen.findByText("Camera front: No frames for 1 s");
  await userEvent.click(within(alert.closest("li")!).getByRole("button", { name: "Reopen" }));
  expect(posts).toMatchObject([{ path: "/api/cmd", body: { type: "camera_reconnect" } }]);
  expect(screen.getByRole("link", { name: /Cameras.*needs attention/ })).toBeTruthy();
});
test("a problem elsewhere leads there", async () => {
  render(<Diagnostics open="log" />);
  say(wrong);
  const row = (await screen.findByText("The calibration of the follower does not match its motors.")).closest("li")!;
  expect(within(row).getByRole("link", { name: /Show/ }).getAttribute("href")).toBe("#/diagnostics/arms");
});
test("writing a calibration asks first, and says that the arm drops", async () => {
  resetPanel(wrong as never);
  render(<Diagnostics open="arms" />);
  expect(await screen.findByRole("cell", { name: "homing_offset" })).toBeTruthy();
  expect(screen.queryByRole("link", { name: /^Show/ })).toBeNull(); // it is here
  await press("Write the file to the follower…");
  expect(posts).toEqual([]);
  const ask = screen.getByRole("dialog");
  expect(within(ask).getByText(/the arm drops/)).toBeTruthy();
  await userEvent.click(within(ask).getByRole("button", { name: "Write" }));
  expect(posts).toMatchObject([{ body: { type: "calib_write", args: { arm: "follower" } } }]);
});
test("the follower drops also when only the leader is written; both arms are written together", async () => {
  const bad = { id: "x", match: false, sha256: null, diff: {} };
  resetPanel({ ...good, calibration: { leader: bad } } as never);
  render(<Diagnostics />);
  await press("Write the file to the leader…");
  expect(within(screen.getByRole("dialog")).getByText(/also when only the leader is written/)).toBeTruthy();
  await press("Cancel");
  say({ ...good, calibration: { leader: bad, follower: bad } });
  await userEvent.click(await screen.findByRole("button", { name: "Write the file to both arms…" }));
  await press("Write");
  expect(posts).toMatchObject([{ body: { args: { arm: "both" } } }]);
});
test("a yes for one device is none for the next", async () => {
  resetPanel(wrong as never);
  render(<Diagnostics />);
  await press("Write the file to the follower…");
  say({ ...wrong, generation: 2 });
  expect(screen.queryByRole("dialog")).toBeNull();
});
test("the question goes away when the calibration is right again", async () => {
  resetPanel(wrong as never);
  render(<Diagnostics />);
  await press("Write the file to the follower…");
  say(good);
  expect(screen.queryByRole("dialog")).toBeNull();
});
test("a tab that only watches cannot write", async () => {
  resetPanel({ ...wrong, operator: false } as never);
  render(<Diagnostics />);
  expect((await screen.findByRole("button", { name: "Write the file to the follower…" }) as HTMLButtonElement).disabled).toBe(true);
});
test("readings are called old when the arm is not connected", async () => {
  resetPanel({ ...good, state: "DISCONNECTED", health_samples: { follower: { age_ms: 9000, suspect_joints: ["pan"], live: false } } } as never);
  render(<Diagnostics />);
  expect(await screen.findByText("Last measured 9 s ago")).toBeTruthy();
  expect(screen.getByText("Connect the arm to measure it.")).toBeTruthy();
  expect(screen.getByText("Readings that cannot be right: Shoulder pan")).toBeTruthy();
  expect(screen.getByRole("link", { name: "Open Operate" }).getAttribute("href")).toBe("#/operate");
});
test("the connection is gone: the last readings stay and are called so", async () => {
  render(<Diagnostics />);
  await screen.findByText("Everything measured is fine.");
  const asked = vi.mocked(fetch).mock.calls.length;
  act(() => usePanel.setState({ link: "lost" }));
  expect(vi.mocked(fetch).mock.calls.length).toBe(asked); // nobody would answer
  expect(screen.getByText(/^Last measured 1/)).toBeTruthy();
  expect(screen.queryByRole("img", { name: "needs attention" })).toBeNull(); // unknown is not a problem
  expect(screen.getByText("Not measured right now.")).toBeTruthy();
  expect(screen.getByText("These are the last readings, not new ones.")).toBeTruthy();
  expect(screen.getAllByRole("figure", { name: "Supply" })).toHaveLength(2);
});
test("installation checks run on a press only, and their problems are told above", async () => {
  render(<Diagnostics open="computer" />);
  expect(await screen.findByText("Not run yet.")).toBeTruthy();
  expect(screen.getByText("Only measured on Linux")).toBeTruthy();
  doctor = { report: { ok: false, failed: 1, warnings: 0, checks: [{ id: "f", status: "fail", name: "FFmpeg", detail: "not found", fix: "Install FFmpeg" }] }, age_s: 0, retry_after_s: 30, error: null };
  await press("Run checks");
  expect(posts).toMatchObject([{ path: "/api/doctor" }]);
  expect(await screen.findByText("Install FFmpeg")).toBeTruthy();
  expect(screen.getByText("Installation checks: 1 failed.")).toBeTruthy();
});
test("every part opens; an unknown one is the arms", async () => {
  const { rerender } = render(<Diagnostics open="cameras" />);
  expect(await screen.findByText(/640 × 480/)).toBeTruthy();
  rerender(<Diagnostics open="loop" />);
  expect(await screen.findByText("60 Hz while the arm is driven")).toBeTruthy();
  expect(screen.getByText("4 ms")).toBeTruthy();
  rerender(<Diagnostics open="connection" />);
  expect(screen.getByRole("figure", { name: "Way to the agent and back" })).toBeTruthy();
  rerender(<Diagnostics open="nonsense" />);
  expect(screen.getAllByRole("figure", { name: "Supply" })).toHaveLength(2);
});
test("the log keeps what happened, and can show the problems alone", async () => {
  render(<Diagnostics open="log" />);
  expect(screen.getByText("Nothing happened yet.")).toBeTruthy();
  say({ ...good, state: "TELEOP" });
  act(() => notify({ text: "Not now" }));
  expect(await screen.findByText("Teleop")).toBeTruthy();
  await userEvent.click(screen.getByRole("radio", { name: "Problems" }));
  expect(screen.queryByText("Teleop")).toBeNull();
  expect(screen.getByText("Not now")).toBeTruthy();
});
test("the report is shown before it is copied, without names", async () => {
  const user = userEvent.setup();
  render(<Diagnostics />);
  await screen.findByText("Everything measured is fine.");
  act(() => notify({ text: `bench-pc cannot write /home/${"alice"}/x` }));
  await user.click(screen.getByRole("button", { name: "Copy report" }));
  const field = screen.getByRole("textbox", { name: "Report for a helper" }) as HTMLTextAreaElement;
  expect(field.value).toContain("agent 0.9");
  expect(field.value).not.toMatch(/bench-pc|alice/);
  await user.click(screen.getByRole("button", { name: "Copy" }));
  expect(await navigator.clipboard.readText()).toBe(field.value);
  expect(screen.getByRole("button", { name: "Copied" })).toBeTruthy();
});
test("where copying is not allowed, that is said", async () => {
  const user = userEvent.setup();
  vi.spyOn(navigator.clipboard, "writeText").mockRejectedValue(new Error("no"));
  render(<Diagnostics />);
  await user.click(await screen.findByRole("button", { name: "Copy report" }));
  await user.click(screen.getByRole("button", { name: "Copy" }));
  expect(await screen.findByText(/copy it yourself/)).toBeTruthy();
});
test("who only watches is led to the camera, and cannot reopen it", async () => {
  resetPanel({ ...good, operator: false, cameras: { front: { ...front.front, problem: "Gone" } }, camera: { problem: "Gone" } } as never);
  render(<Diagnostics open="log" />);
  expect(await screen.findByRole("link", { name: "Show: Cameras" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Reopen" })).toBeNull();
});
test("limits of the device before this one judge nothing", async () => {
  render(<Diagnostics />);
  await screen.findByText("Warns at 11 V, stops at 10.5 V");
  vi.stubGlobal("fetch", vi.fn(async () => json({}, 500)));
  say({ ...good, generation: 2 });
  expect(screen.queryByText("Warns at 11 V, stops at 10.5 V")).toBeNull();
});
test("without a connection no way to the agent is claimed", () => {
  addRoundTrip(12);
  render(<Diagnostics open="connection" />);
  expect(screen.getByText("12 ms")).toBeTruthy();
  act(() => usePanel.setState({ link: "lost" }));
  expect(screen.queryByText("12 ms")).toBeNull();
});
test("a low supply is called low, and a hot servo high", async () => {
  resetMeasure();
  resetPanel({ ...good, voltage_v: { follower: 10.8, leader: 4.2 }, temp_c: { follower: { pan: 66 } } } as never);
  render(<Diagnostics />);
  expect((await screen.findByText("low")).parentElement!.textContent).toBe("10.8 Vlow");
  expect(screen.getByText("too low").parentElement!.textContent).toBe("4.2 Vtoo low");
  expect(screen.getByText("high").parentElement!.textContent).toBe("66 °Chigh");
  expect(screen.getByText("The charts show the last minute.")).toBeTruthy();
});
test("a chart is as wide as what is known, and has no scale under zero", () => {
  resetMeasure();
  const clock = vi.spyOn(performance, "now").mockReturnValue(1_000_000);
  addRoundTrip(2, 970_000); addRoundTrip(2);
  resetPanel(good as never);
  render(<Diagnostics open="connection" />);
  const chart = screen.getByRole("figure", { name: "Way to the agent and back" });
  expect(chart.textContent).toBe("Way to the agent and back200");
  expect(Number(/^M([\d.]+)/.exec(chart.querySelector("path")!.getAttribute("d")!)![1])).toBeCloseTo(50, -1); // 30 s of the last minute
  clock.mockRestore();
});
