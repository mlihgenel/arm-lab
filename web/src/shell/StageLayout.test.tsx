import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { screenWidth } from "../test/panel";
import { StageLayout } from "./StageLayout";
import { safeArea, useSafeArea } from "./safeArea";

const box = (left: number, top: number, width: number, height: number) => new DOMRect(left, top, width, height);
const stage = box(88, 0, 1278, 768);
const top = 64;
const panel = box(1034, 80, 312, 400);
const cameras = box(108, 601, 404, 147);

test("closing the panel widens the safe area", () => {
  const open = safeArea(stage, { top, panel, bottom: [cameras] });
  expect(open).toEqual({ left: 0, top: 64, right: 332, bottom: 167 });
  expect(safeArea(stage, { top, panel: null, bottom: [cameras] })).toEqual({ ...open, right: 0 });
});

function Area() { return <output>{JSON.stringify(useSafeArea())}</output>; }
const sample = <StageLayout panel={<p>joints</p>} cameras={<p>front</p>} dock={<button>Stop</button>}><Area /></StageLayout>;

test("the dock stays when the panel is hidden", async () => {
  screenWidth(1366);
  render(sample);
  expect(screen.getByText("joints")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Hide panel" }));
  expect(screen.queryByText("joints")).toBeNull();
  expect(screen.getByText("Stop")).toBeTruthy();
  await userEvent.click(screen.getByRole("button", { name: "Show panel" }));
  expect(screen.getByText("joints")).toBeTruthy();
});

test("between 900 and 1200 px the panel starts closed", () => {
  screenWidth(1000);
  render(sample);
  expect(screen.queryByText("joints")).toBeNull();
  expect(screen.getByRole("button", { name: "Show panel" })).toBeTruthy();
});

test("below 900 px nothing floats", () => {
  screenWidth(500);
  const { container } = render(sample);
  expect(container.querySelector("[data-floating]")).toBeNull();
  expect(screen.getByText("joints")).toBeTruthy();
  expect(screen.getByText("Stop")).toBeTruthy();
  expect(screen.getByRole("status").textContent).toBe('{"left":0,"top":0,"right":0,"bottom":0}');
});
