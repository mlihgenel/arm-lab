import { expect, test } from "vitest";
import { status } from "../test/panel";
import { stateName } from "./stateName";

test("an arm that the sliders move is not parking, though the agent counts both as one state", () => {
  const { job } = status();
  expect(stateName(status({ state: "PARKING", job: { ...job, phase: "by_hand" } }))).toBe("Moving");
  expect(stateName(status({ state: "PARKING", job: { ...job, phase: "" } }))).toBe("Parking");
  expect(stateName(status({ state: "IDLE" }))).toBe("Connected");
});
