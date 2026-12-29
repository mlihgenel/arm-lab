import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { openCalibration, resetCalibration, useCalibration } from "../../state/calibrate";
import { resetConfig } from "../../state/config";
import { usePanel } from "../../state/panel";
import { resetSetup, setSetup, useSetup } from "../../state/setup";
import { json, resetPanel, status } from "../../test/panel";
import { files, found, port, profile, setupAgent, type FakeSetup } from "../../test/setupAgent";
import Setup from "./Setup";

vi.mock("../../stage/RecordedArm", () => ({ RecordedArm: ({ label, marked, measured }: { label: string; marked?: string | null; measured: object }) => <div role="img" aria-label={label} data-marked={marked ?? ""} data-pose={JSON.stringify(measured)} /> }));
let agent: FakeSetup;
const say = (over: object) => act(() => usePanel.setState({ link: "open", status: status({ mode: "setup", ...over } as never) }));
const button = (name: string | RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;
const press = (name: string | RegExp) => userEvent.click(button(name));
const card = (name: string) => within(screen.getByRole("heading", { name }).closest("section")!);
beforeEach(() => {
  sessionStorage.clear(); resetPanel({ mode: "setup" }); resetSetup(); resetCalibration(); resetConfig();
  agent = setupAgent();
  agent.answer["/api/config"] = { mode: "setup", generation: 1, setup_cancel: false, setup_profile: null };
});
const open = async () => { render(<Setup />); await waitFor(() => expect(useSetup.getState().files.dir).toBe("/calib")); };
const bothArms = () => { agent.ports = { ...agent.ports, roles: { follower: port("f"), leader: port("l") } }; };

test("the ports are found by pulling cables, and then the cameras are next", async () => {
  await open();
  expect(button("Next").disabled).toBe(true);
  expect(screen.getByText("Find both arms to go on.")).toBeTruthy();
  for (const arm of ["Follower", "Leader"]) {
    await userEvent.click(card(arm).getByRole("button", { name: "Find this arm" }));
    await press("Cable is out"); await press("Cable is back");
    expect(card(arm).getByText("Found")).toBeTruthy();
  }
  await press("Next");
  expect(screen.getByRole("heading", { name: "Cameras" })).toBeTruthy();
  await press("Back");
  expect(screen.getByRole("heading", { name: "Which USB port is each arm on?" })).toBeTruthy();
});
test("who has no arm yet is told how to try the simulated one", async () => {
  await open();
  await press(/USB ports on this computer/);
  expect(screen.getByText("armlab open --local sim")).toBeTruthy();
});
test("a setup that began from the device list leads back to it; one that can be cancelled does not", async () => {
  sessionStorage.setItem("armlab.launcher-port", "8790");
  await open();
  expect(screen.getByRole("link", { name: "Change device" })).toHaveAttribute("href", "http://127.0.0.1:8790/");
  act(() => setSetup({ leavable: true }));
  expect(screen.queryByRole("link", { name: "Change device" })).toBeNull();
});
test("a tab without control, and a lost link, can look but not press", async () => {
  await open();
  say({ operator: false });
  expect(card("Follower").getByRole<HTMLButtonElement>("button", { name: "Find this arm" }).disabled).toBe(true);
  expect(screen.getByText("Another tab has control. Take control to go on.")).toBeTruthy();
  say({});
  expect(card("Follower").getByRole<HTMLButtonElement>("button", { name: "Find this arm" }).disabled).toBe(false);
  act(() => usePanel.setState({ link: "lost" }));
  expect(card("Follower").getByRole<HTMLButtonElement>("button", { name: "Find this arm" }).disabled).toBe(true);
});
test("found cameras show what they gave; one that cannot be used says so", async () => {
  bothArms(); await open();
  await press("2. Cameras");
  agent.found = [found("front", 640), { ...found("wrist", 640), lerobot: { ok: false, error: "no mode" } }];
  await press("Find cameras");
  expect(screen.getAllByText("Works")).toHaveLength(1);
  expect(screen.getByText("Cannot be used")).toBeTruthy();
  expect(screen.getByRole("img", { name: "Camera front" })).toBeTruthy();
  await press("Remove camera wrist");
  expect(screen.queryByText("Cannot be used")).toBeNull();
});
test("a camera typed by hand needs a size that can be one", async () => {
  bothArms(); await open();
  await press("2. Cameras"); await press("Add a camera by hand");
  await userEvent.type(screen.getByLabelText("Path or index"), "0");
  const width = screen.getByLabelText("Width");
  await userEvent.clear(width);
  expect(button("Preview").disabled).toBe(true);
  act(() => setSetup({ step: "save" }));
  expect(screen.getByText("Check the size and speed of “front”.")).toBeTruthy();
});
test("writing a calibration asks first, and says that the follower goes limp", async () => {
  bothArms(); await open();
  await press("3. Calibration");
  await waitFor(() => expect(card("Follower").getByText("Needs calibration")).toBeTruthy());
  agent.posts = [];
  await userEvent.click(card("Follower").getByRole("button", { name: "Write “old” to the motors" }));
  const asked = within(screen.getByRole("dialog"));
  expect(asked.getByText("/calib/old.json")).toBeTruthy(); // names are not unique
  expect(asked.getByText(/it goes limp while the values are written/)).toBeTruthy();
  expect(agent.posts).toEqual([]);
  await userEvent.click(asked.getByRole("button", { name: "Cancel" }));
  expect(agent.posts).toEqual([]);
  await userEvent.click(card("Follower").getByRole("button", { name: "Write “old” to the motors" }));
  await press("I am holding it, write");
  expect(agent.posts[0]).toEqual({ path: "/api/setup/calibration/write", body: { role: "follower", id: "old", path: "/calib/old.json", sha256: "sha-old", stops: 0 } });
});
test("a file is chosen, and arms whose ranges do not fit are told", async () => {
  bothArms();
  agent.checks.follower = files(["old", false], ["new", true]);
  agent.answer["/api/setup/calibration/span"] = { warnings: [{ joint: "pan", narrower: "leader", message: "The leader moves less than the follower." }] };
  await open(); await press("3. Calibration");
  await waitFor(() => expect(card("Follower").getByText("Ready")).toBeTruthy());
  await userEvent.click(card("Follower").getByText(/Calibration files/));
  await userEvent.click(card("Follower").getByRole("radio", { name: /old/ }));
  expect(card("Follower").getByText("Choose a file")).toBeTruthy();
  expect(screen.getByText("The leader moves less than the follower.")).toBeTruthy();
  await press("Calibrate the leader again");
  expect(screen.getByRole("heading", { name: "Calibrate the leader" })).toBeTruthy();
});
const live = (state: string, raw = 0, over = {}) => ({ ok: true, role: "leader", state, message: "", homed: state !== "ready", full_turn: [], result: null, joints: { pan: { raw, deg: raw / 10, min: Math.min(0, raw), max: Math.max(0, raw), min_deg: 0, max_deg: raw / 10 }, jaw: { raw: 0, deg: 0, min: 0, max: 0, min_deg: 0, max_deg: 0 } }, ...over });
test("an arm is calibrated by hand: the joint in the hand is marked, and no other step opens meanwhile", async () => {
  bothArms(); await open(); await press("3. Calibration");
  await waitFor(() => expect(card("Leader").getByText("Needs calibration")).toBeTruthy());
  await userEvent.click(card("Leader").getByRole("button", { name: "Calibrate the leader" }));
  expect(button("Start").disabled).toBe(true);
  await userEvent.click(screen.getByRole("checkbox", { name: "The leader stands free and can be moved" }));
  agent.answer["/api/setup/calibrate/start"] = agent.calibrating = live("ready");
  await press("Start");
  expect(screen.getByText("Step 2 of 4 · Middle pose")).toBeTruthy();
  expect(button("1. Ports").disabled).toBe(true);
  agent.answer["/api/setup/calibrate/home"] = live("recording"); agent.calibrating = live("recording", 500);
  await press("The arm is in this pose");
  await waitFor(() => expect(screen.getByRole("img", { name: /as it stands now/ }).dataset.marked).toBe("pan"));
  expect(screen.getByText("Not moved yet: Gripper.")).toBeTruthy();
  agent.calibrating = live("cancelled", 500, { message: "Emergency stop." });
  expect(await screen.findByRole("heading", { name: "The leader is not usable yet" })).toBeTruthy();
  expect(screen.getByText("The arm is still limp. Put it down safely.")).toBeTruthy();
  await press("Choose a file");
  expect(button("1. Ports").disabled).toBe(false);
});
test("what is saved is shown before, and each row leads to its step", async () => {
  bothArms(); await open();
  agent.answer["/api/setup/devices"] = { devices: [{ name: "lab", valid: true, same_arms: true, ids: ["f", "l"] }, { name: "other", valid: true, same_arms: false, ids: ["a", "b"] }], default: null };
  await press("4. Save");
  await waitFor(() => expect((screen.getByLabelText("Device to update") as HTMLSelectElement).value).toBe("lab"));
  await userEvent.click(screen.getByRole("radio", { name: "New device" }));
  await userEvent.clear(screen.getByLabelText("Device name"));
  expect(screen.getByText("Give the device a name.")).toBeTruthy();
  await userEvent.type(screen.getByLabelText("Device name"), "bench");
  agent.posts = [];
  await press("Save device");
  expect(agent.posts[0]).toMatchObject({ path: "/api/setup/save", body: { name: "bench", update: false } });
  expect(button("Change Follower").disabled).toBe(true); // it is being applied
});
test("setup that was started from a device can be left, after a question", async () => {
  agent.answer["/api/config"] = { mode: "setup", generation: 1, setup_cancel: true, setup_profile: profile };
  bothArms(); await open();
  await press("Leave without saving");
  expect(agent.posts).toEqual([]);
  await press("Leave setup");
  expect(agent.posts).toEqual([{ path: "/api/setup/cancel", body: undefined }]);
});
test("a first setup can be left as well: the simulated arm is there", async () => {
  agent.answer["/api/config"] = { mode: "setup", generation: 1, setup_cancel: true, setup_profile: null };
  bothArms(); await open();
  expect(screen.queryByText("armlab open --local sim")).toBeNull();
  await press("Leave without saving");
  expect(screen.getByText(/You can set up your arms at any time/)).toBeTruthy();
  await press("Leave setup");
  expect(agent.posts).toEqual([{ path: "/api/setup/cancel", body: undefined }]);
});
test("an arm can be calibrated later", async () => {
  bothArms(); await open();
  await press("3. Calibration");
  await press("Calibrate later");
  expect(screen.getByRole("heading", { name: "Save the device" })).toBeTruthy();
  expect(screen.getByText("Calibrate the follower before the first Connect.")).toBeTruthy();
});
test("one arm that was calibrated is saved with one press", async () => {
  agent.answer["/api/config"] = { mode: "setup", generation: 1, setup_cancel: true, setup_profile: profile };
  bothArms(); render(<Setup only="leader" />);
  expect(await screen.findByRole("heading", { name: "Calibrate the leader" })).toBeTruthy();
  act(() => useCalibration.setState({ status: { role: "leader", state: "saved", message: "", homed: true, full_turn: [], joints: {}, result: { id: "l7", path: "/calib/l7.json", backup: "" } } }));
  agent.posts = [];
  act(() => setSetup({ checking: { follower: false, leader: true } })); // the motors are read after the save
  expect((screen.getByRole("button", { name: /Finish/ }) as HTMLButtonElement).disabled).toBe(true);
  act(() => setSetup({ checking: { follower: false, leader: false } }));
  await press("Finish");
  await waitFor(() => expect(agent.posts.find(({ path }) => path === "/api/setup/save")?.body).toMatchObject({ name: "lab", update: true }));
});
test("a setup that this tab cannot leave has nothing to go back to", async () => {
  await open();
  expect(screen.queryByRole("button", { name: "Leave without saving" })).toBeNull();
});
test("an arm still limp from before the page was loaded is taken up", async () => {
  bothArms(); agent.calibrating = live("recording", 300);
  await open();
  expect(await screen.findByRole("heading", { name: "Calibrate the leader" })).toBeTruthy();
  expect(screen.getByText("Step 3 of 4 · Range of motion")).toBeTruthy();
});

test("an arm that another tab makes limp later is shown in this one too", async () => {
  bothArms(); await open();
  vi.useFakeTimers({ shouldAdvanceTime: true });
  say({ operator: false });
  agent.calibrating = { ok: true, role: "follower", state: "recording", message: "", homed: true, full_turn: [], joints: {}, result: null };
  await act(() => vi.advanceTimersByTimeAsync(2500));
  expect(screen.getByRole("heading", { name: "Calibrate the follower" })).toBeTruthy();
  expect(button("1. Ports").disabled).toBe(true);
  vi.useRealTimers();
});
test("while it is not known whether the arm is limp, the page says to hold it", async () => {
  bothArms(); await open();
  await press("3. Calibration");
  act(() => { openCalibration("follower"); useCalibration.setState({ unsure: true }); setSetup({ limp: true }); });
  expect(screen.getByRole("alert")).toHaveTextContent("The arm may be limp: hold it");
  expect(button("Cancel").disabled).toBe(false);
  expect(button("1. Ports").disabled).toBe(true);
});
test("a limp arm is shown at once, also when the ports take long to read", async () => {
  bothArms();
  agent.calibrating = { ok: true, role: "leader", state: "ready", message: "", homed: false, full_turn: [], joints: {}, result: null };
  const answered = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn((url: string, options?: RequestInit) => (url.endsWith("/setup/ports") ? new Promise(() => {}) : answered(url, options))));
  render(<Setup />);
  expect(await screen.findByRole("heading", { name: "Calibrate the leader" })).toBeTruthy();
});
test("setup is begun again only when nothing is in the way, and the one reason is told", async () => {
  render(<Setup />);
  const cases: [object, string][] = [
    [{ operator: false }, "Take control to set up the arms."], [{ transitioning: true }, "Changing agent mode…"], [{ sim: true }, "Setup is for the real arms. Switch to the real arm first."],
    [{ state: "IDLE" }, "Disconnect the arms before the setup."], [{ state: "DISCONNECTED", job: { dataset: "cup" } }, "Finish the recording before the setup."],
  ];
  for (const [over, why] of cases) {
    say({ mode: "run", state: "DISCONNECTED", ...over });
    expect(screen.getByText(why)).toBeTruthy();
    expect(button("Run setup again").disabled).toBe(true);
  }
  say({ mode: "run", state: "DISCONNECTED" });
  agent.refuse["/api/setup/begin"] = "Finish queued or running jobs before running setup.";
  await press("Run setup again");
  expect(await screen.findByText("Finish queued or running jobs before running setup.")).toBeTruthy();
  expect(agent.posts).toEqual([{ path: "/api/setup/begin", body: undefined }]);
  vi.mocked(fetch).mockImplementation(async () => json({ ok: true, mode: "setup" }));
  await press("Run setup again");
  expect(screen.queryByText("Finish queued or running jobs before running setup.")).toBeNull();
});
test("the first setup says what is needed, and lets the simulated arm go before it begins", async () => {
  agent.answer["/api/cmd"] = { type: "ack", v: 1, id: "1", cmd: "disconnect", t: 0 };
  agent.answer["/api/config"] = { mode: "run", generation: 1, needs_setup: true };
  render(<Setup />);
  say({ mode: "run", state: "IDLE", sim: true });
  expect(await screen.findByRole("heading", { name: "Set up your arms" })).toBeTruthy();
  expect(screen.getByText("Both arms on USB")).toBeTruthy();
  await press("Start setup");
  await waitFor(() => expect(agent.posts).toEqual([{ path: "/api/cmd", body: expect.objectContaining({ type: "disconnect", args: { park: false } }) }]));
  say({ mode: "run", state: "DISCONNECTED", sim: true });
  await waitFor(() => expect(agent.posts.at(-1)?.path).toBe("/api/setup/begin"));
});
test("the first setup waits while the simulated arm works", async () => {
  agent.answer["/api/config"] = { mode: "run", generation: 1, needs_setup: true };
  render(<Setup />);
  say({ mode: "run", state: "TELEOP", sim: true });
  expect(await screen.findByText("Stop what the simulated arm does first.")).toBeTruthy();
  expect(button("Start setup").disabled).toBe(true);
});
test("one arm: the page says which one, and begins by a press", async () => {
  render(<Setup only="follower" />);
  say({ mode: "run", state: "DISCONNECTED" });
  expect(screen.getByRole("heading", { name: "Calibrate the follower" })).toBeTruthy();
  expect(agent.posts).toEqual([]);
  await press("Begin");
  expect(agent.posts).toEqual([{ path: "/api/setup/begin", body: undefined }]);
});
test("what could not be read while the tab from before still had control is read once this one has it", async () => {
  for (const path of ["ports", "cameras"]) agent.refuse[`/api/setup/${path}`] = "Another tab has control.";
  say({ operator: false });
  await open();
  await waitFor(() => expect(useSetup.getState().error).toBe("Another tab has control."));
  expect(useSetup.getState().ports).toEqual([]);
  agent.refuse = {};
  say({});
  await waitFor(() => expect(useSetup.getState().ports).toHaveLength(2));
  await waitFor(() => expect(useSetup.getState().known).toEqual(["/dev/video0"]));
  expect(useSetup.getState().error).toBe("");
});
