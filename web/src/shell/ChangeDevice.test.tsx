import { act, render, screen } from "@testing-library/react";
import { beforeEach, expect, test } from "vitest";
import { rememberLauncher } from "../api/session";
import { usePanel } from "../state/panel";
import { resetPanel, status } from "../test/panel";
import { ChangeDevice } from "./ChangeDevice";

beforeEach(() => sessionStorage.clear());
const link = () => screen.queryByRole("link", { name: "Change device" });

test("leads back to the device list, but not away from an arm that is connected", () => {
  rememberLauncher("#pair=abc&launcher=8790");
  resetPanel({ state: "IDLE" });
  render(<ChangeDevice />);
  expect(link()).toBeNull();
  expect(screen.getByRole("button", { name: "Change device" })).toBeDisabled();
  expect(screen.getByText("Disconnect the arms before changing the device.")).toBeVisible();
  const become = (over: Parameters<typeof status>[0]) => act(() => usePanel.setState({ status: status(over) }));
  become({ state: "DISCONNECTED", transitioning: true });
  expect(link()).toBeNull();
  become({ state: "DISCONNECTED", switch: { step: "connecting", to: "sim", message: null } as never });
  expect(link()).toBeNull(); // between two arms: neither is connected for a moment
  become({ state: "DISCONNECTED" });
  expect(link()).toHaveAttribute("href", "http://127.0.0.1:8790/");
  become({ state: "DISCONNECTED", mode: "setup" });
  expect(link()).not.toBeNull();
  act(() => usePanel.setState({ link: "lost" })); // the agent is gone: its list may still be there
  expect(link()).not.toBeNull();
});

test("opened some other way, it gives the command instead", () => {
  resetPanel({ state: "DISCONNECTED" });
  render(<ChangeDevice />);
  expect(link()).toBeNull();
  expect(screen.getByText("armlab open --choose")).toBeVisible();
});
