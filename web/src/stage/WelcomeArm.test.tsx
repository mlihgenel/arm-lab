import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { usePanel } from "../state/panel";
import { setPrefs } from "../state/prefs";
import { resetPanel, status } from "../test/panel";
import { WelcomeArm } from "./WelcomeArm";

const calls: string[] = [];
const plays: unknown[][] = [];
const note = (name: string) => (value?: unknown) => { calls.push(value === undefined || typeof value === "object" ? name : `${name} ${value}`); };
const renderer = Object.fromEntries(["attach", "detach", "welcome", "setSafeArea", "setJoints", "setLive", "setTable", "turnGripper", "play"].map((name) => [name, note(name)]));
Object.assign(renderer, { setPlay: (...how: unknown[]) => { plays.push(how); } });
let made: unknown = renderer;
vi.mock("./loadRenderer", () => ({ loadRenderer: async () => made }));
vi.mock("../api/live", () => ({ live: { joints: () => () => {} } }));
vi.mock("../state/scene3d", () => ({ useScene3d: () => ({ scene: "cube" }) }));
const covered = { left: 400, top: 64, right: 0, bottom: 200 };
beforeEach(() => { calls.length = plays.length = 0; setPrefs({ sway: null, graphics: "auto" }); made = renderer; resetPanel({ state: "DISCONNECTED" as never }); });

test("Home takes the 3D view over, and gives it back when it is left", async () => {
  const setTable = vi.spyOn(renderer, "setTable" as never);
  const { unmount } = render(<WelcomeArm covered={covered} beside />);
  await waitFor(() => expect(calls).toContain("welcome true"));
  expect(calls).toContain("attach");
  expect(setTable).toHaveBeenCalledWith(null); // the table of the simulation stays on its pages
  expect(calls).not.toContain("welcome false");
  unmount();
  expect(calls.slice(-2)).toEqual(["detach", "welcome false"]);
});

test("a 3D view that was away does not keep the pose of an arm that went meanwhile", async () => {
  const setJoints = vi.spyOn(renderer, "setJoints" as never);
  render(<WelcomeArm covered={covered} beside />);
  await waitFor(() => expect(calls).toContain("attach"));
  expect(setJoints).toHaveBeenCalledWith({ follower: {}, leader: {} });
});

test("without 3D a picture of the arm stands in the free place", async () => {
  made = null;
  render(<WelcomeArm covered={covered} beside />);
  const place = screen.getByRole("img", { name: /^The arm/ });
  await waitFor(() => expect(place.querySelector("img")).not.toBeNull());
  expect(place.querySelector("img")!.style.inset).toBe("64px 0px 200px 400px");
});

test("each button lets the drawing move, and sends nothing to the agent", async () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<WelcomeArm covered={covered} beside />);
  for (const [name, motion] of [["Wave", "wave"], ["Bow", "bow"], ["Look around", "look"], ["Pick up", "pick"], ["Dance", "dance"]]) {
    await userEvent.click(await screen.findByRole("button", { name }));
    expect(calls.at(-1)).toBe(`play ${motion}`);
  }
  expect(screen.getByText("Only the drawing moves.")).toBeTruthy();
  expect(fetch).not.toHaveBeenCalled();
});

test("the arm moves slowly by itself until that is stopped, and the choice is kept", async () => {
  const { unmount } = render(<WelcomeArm covered={covered} beside />);
  await userEvent.click(await screen.findByRole("button", { name: "Stand still" }));
  expect(plays.at(0)).toEqual([true, true]);
  expect(plays.at(-1)).toEqual([true, false]);
  unmount();
  render(<WelcomeArm covered={covered} beside />);
  expect(await screen.findByRole("button", { name: "Move slowly" })).toBeTruthy();
});

test("who asked for less movement, or has a weak computer, gets none unasked", async () => {
  const media = globalThis.matchMedia;
  vi.stubGlobal("matchMedia", (query: string) => (query.includes("reduced-motion") ? { matches: true } : media(query)));
  const { unmount } = render(<WelcomeArm covered={covered} beside />);
  expect(await screen.findByRole("button", { name: "Move slowly" })).toBeTruthy();
  unmount();
  vi.stubGlobal("matchMedia", media);
  setPrefs({ graphics: "low" });
  render(<WelcomeArm covered={covered} beside />);
  expect(await screen.findByRole("button", { name: "Move slowly" })).toBeTruthy();
  expect(plays.every(([, idle]) => idle === false)).toBe(true);
});

test("a real arm is shown as it stands: nothing plays, and nothing offers to", async () => {
  render(<WelcomeArm covered={covered} beside />);
  await screen.findByRole("button", { name: "Wave" });
  for (const state of ["CONNECTING", "IDLE", "ESTOP", "ERROR"]) {
    act(() => usePanel.setState({ status: status({ state: state as never }) }));
    expect(plays.at(-1)![0], state).toBe(false);
    expect(screen.queryByRole("button", { name: "Wave" })).toBeNull();
    const known = !["CONNECTING", "ERROR"].includes(state); // else nothing tells where it is now
    expect(Boolean(screen.queryByText("The arm as it stands now. The moves come back when you disconnect it.")), state).toBe(known);
  }
  act(() => usePanel.setState({ link: "lost", status: status({ state: "DISCONNECTED" as never }) })); // nobody knows
  expect(plays.at(-1)![0]).toBe(false);
  expect(screen.queryByText(/^The arm as it stands now/)).toBeNull();
});
test("a simulated arm that is connected takes nothing from Home: the drawing goes on, and says that it is one", async () => {
  render(<WelcomeArm covered={covered} beside />);
  await screen.findByRole("button", { name: "Wave" });
  for (const state of ["CONNECTING", "IDLE", "TELEOP", "ESTOP", "ERROR", "DISCONNECTED"]) {
    act(() => usePanel.setState({ status: status({ sim: true, state: state as never }) }));
    expect(plays.at(-1), state).toEqual([true, true]);
    expect(screen.getByRole("button", { name: "Wave" })).toBeTruthy();
    expect(screen.getByText("Only the drawing moves.")).toBeTruthy();
  }
  act(() => usePanel.setState({ status: status({ state: "IDLE" as never }) })); // the real one took its place
  expect(plays.at(-1)![0]).toBe(false);
  act(() => usePanel.setState({ link: "lost", status: status({ sim: true, state: "IDLE" as never }) }));
  expect(plays.at(-1)![0]).toBe(false);
});
