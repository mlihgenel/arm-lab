import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { resetPanel } from "../test/panel";
import { WelcomeArm } from "./WelcomeArm";

const calls: string[] = [];
const note = (name: string) => (value?: unknown) => { calls.push(value === undefined || typeof value === "object" ? name : `${name} ${value}`); };
const renderer = Object.fromEntries(["attach", "detach", "welcome", "setSafeArea", "setJoints", "setLive", "setTable", "turnGripper"].map((name) => [name, note(name)]));
let made: unknown = renderer;
vi.mock("./loadRenderer", () => ({ loadRenderer: async () => made }));
vi.mock("../api/live", () => ({ live: { joints: () => () => {} } }));
vi.mock("../state/scene3d", () => ({ useScene3d: () => ({ scene: "cube" }) }));
const covered = { left: 400, top: 64, right: 0, bottom: 200 };
beforeEach(() => { calls.length = 0; made = renderer; resetPanel({ state: "DISCONNECTED" as never }); });

test("Home takes the 3D view over, and gives it back when it is left", async () => {
  const setTable = vi.spyOn(renderer, "setTable" as never);
  const { unmount } = render(<WelcomeArm covered={covered} />);
  await waitFor(() => expect(calls).toContain("welcome true"));
  expect(calls).toContain("attach");
  expect(setTable).toHaveBeenCalledWith(null); // the table of the simulation stays on its pages
  expect(calls).not.toContain("welcome false");
  unmount();
  expect(calls.slice(-2)).toEqual(["detach", "welcome false"]);
});

test("without 3D a picture of the arm stands in the free place", async () => {
  made = null;
  render(<WelcomeArm covered={covered} />);
  const place = screen.getByRole("img", { name: "The arm" });
  await waitFor(() => expect(place.querySelector("img")).not.toBeNull());
  expect(place.querySelector("img")!.style.inset).toBe("64px 0px 200px 400px");
});
