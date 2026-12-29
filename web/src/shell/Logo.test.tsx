import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { GRIPPER_PARTS, Logo } from "./Logo";

test("the logo of the panel is the gripper alone, and is read out as arm-lab", () => {
  render(<Logo />);
  const drawn = [...screen.getByRole("img", { name: "arm-lab" }).querySelectorAll("path")].map((path) => path.getAttribute("d"));
  expect(drawn).toEqual([GRIPPER_PARTS.allInk, GRIPPER_PARTS.allAccent]);
});
