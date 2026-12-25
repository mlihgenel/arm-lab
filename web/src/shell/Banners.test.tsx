import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import { emptyPanel, usePanel } from "../state/panel";
import { status } from "../test/panel";
import { Banners } from "./Banners";

const show = (more: Parameters<typeof status>[0]) =>
  act(() => usePanel.setState({ ...emptyPanel, access: "open", link: "open", status: status(more) }));
beforeEach(() => { usePanel.setState(emptyPanel); render(<Banners />); });

test("what the agent has to say is shown in every state, until it is dismissed", async () => {
  show({ state: "IDLE", message: "follower: gripper is warm" });
  expect(screen.getByText("follower: gripper is warm")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByText("follower: gripper is warm")).toBeNull();
  show({ state: "IDLE", message: null });
  show({ state: "IDLE", message: "follower: gripper is warm" }); // it is warm again
  expect(screen.getByText("follower: gripper is warm")).toBeTruthy();
  show({ state: "ESTOP", message: "Episode 1 was complete, so it was saved." });
  expect(screen.getByText(/Emergency stop is on/)).toBeTruthy();
  expect(screen.getByText("Episode 1 was complete, so it was saved.")).toBeTruthy();
});

test("nothing is said twice", () => {
  show({ state: "ERROR", message: "It broke" });
  expect(screen.getAllByText("It broke")).toHaveLength(1);
  const camera = { ...status().camera, problem: "No picture" };
  show({ state: "IDLE", message: "No picture", camera }); // the camera's own tile says it
  expect(screen.queryByText("No picture")).toBeNull();
  show({ state: "IDLE", message: "Worker not responding", worker_stale: true });
  expect(screen.queryByText("Worker not responding")).toBeNull();
});

test("an emergency stop that is on during setup is unlocked after it", () => {
  show({ state: "ESTOP", mode: "setup" });
  expect(screen.getByText("E-STOP is latched. It will carry into run mode; unlock after setup.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Unlock" })).toBeNull();
});

test("an error says what was measured too, and leads to where it can be looked at", () => {
  show({ state: "ERROR", failure_hint: "overtemp", message: "shoulder_pan temperature 72 °C (stop threshold 70 °C)" });
  expect(screen.getByRole("alert").textContent).toMatch(/A servo is too hot.*shoulder_pan temperature 72 °C/);
  expect(screen.getByRole("link", { name: "Open Diagnostics" }).getAttribute("href")).toBe("#/diagnostics");
  show({ state: "ERROR", failure_hint: "overtemp", message: null });
  expect(screen.getByRole("alert").textContent).toMatch(/A servo is too hot/);
});
