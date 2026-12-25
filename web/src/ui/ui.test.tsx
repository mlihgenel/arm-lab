import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { expect, test, vi } from "vitest";
import { Button, CheckList, Dialog, DialogSafety, Field, Menu, NumberField, Panel, Progress, Segmented, StatusDot, Toast } from ".";

const user = userEvent.setup();

test("Button with why is disabled and shows the reason", async () => {
  const run = vi.fn();
  render(<Button why="Connect the arm first." onClick={run}>Start</Button>);
  const button = screen.getByRole("button", { name: "Start" });
  await user.click(button);
  expect(run).not.toHaveBeenCalled();
  expect(button).toHaveProperty("disabled", true);
  expect(button).toHaveAccessibleDescription("Connect the arm first.");
  expect(screen.getByText("Connect the arm first.")).toBeTruthy();
});

test("a busy Button cannot be pressed twice", async () => {
  const run = vi.fn();
  render(<Button busy onClick={run}>Start</Button>);
  await user.click(screen.getByRole("button"));
  expect(run).not.toHaveBeenCalled();
  expect(screen.getByRole("button").getAttribute("aria-busy")).toBe("true");
});

test("Segmented moves with the arrow keys and skips disabled options", async () => {
  function Sample() {
    const [value, set] = useState("a");
    return <Segmented label="Where" value={value} onChange={set} options={[
      { value: "a", label: "A" }, { value: "b", label: "B", disabled: true }, { value: "c", label: "C" }]} />;
  }
  render(<Sample />);
  const chosen = () => screen.getByRole("radio", { checked: true }).textContent;
  await user.tab();
  expect(document.activeElement?.textContent).toBe("A");
  await user.keyboard("{ArrowRight}");
  expect(chosen()).toBe("C");
  expect(document.activeElement?.textContent).toBe("C");
  await user.keyboard("{ArrowRight}");
  expect(chosen()).toBe("A");
  await user.keyboard("{ArrowLeft}");
  expect(chosen()).toBe("C");
});

test("Field links its error to the input", () => {
  render(<Field label="Name" hint="Letters only." error="Already used."><input /></Field>);
  const input = screen.getByLabelText("Name");
  expect(input.getAttribute("aria-invalid")).toBe("true");
  expect(input).toHaveAccessibleDescription("Letters only. Already used.");
});

test("NumberField says what is wrong instead of changing the value", async () => {
  const change = vi.fn();
  render(<NumberField label="Rate" value={30} min={1} max={60} unit="Hz" onChange={change} />);
  const input = screen.getByLabelText("Rate") as HTMLInputElement;
  await user.clear(input);
  await user.type(input, "90");
  expect(input.value).toBe("90");
  expect(screen.getByText("Enter a number from 1 to 60.")).toBeTruthy();
  expect(change).toHaveBeenLastCalledWith(null);
  await user.clear(input);
  await user.type(input, "45");
  expect(change).toHaveBeenLastCalledWith(45);
  expect(screen.queryByText("Enter a number from 1 to 60.")).toBeNull();
});

test("StatusDot has a text label", () => {
  render(<StatusDot tone="ok" label="Connected" />);
  expect(screen.getByText("Connected")).toBeTruthy();
});

test("a collapsed Panel keeps its title and can be opened with the keyboard", async () => {
  render(<Panel title="Joints" collapsible><p>values</p></Panel>);
  const toggle = screen.getByRole("button", { name: "Joints" });
  await user.click(toggle);
  expect(screen.queryByText("values")).toBeNull();
  expect(screen.getByRole("heading", { name: "Joints" })).toBeTruthy();
  toggle.focus();
  await user.keyboard("{Enter}");
  expect(screen.getByText("values")).toBeTruthy();
});

test("CheckList names each state and offers the fix of what is missing", async () => {
  const run = vi.fn();
  render(<CheckList items={[
    { key: "a", ok: true, label: "Leader arm" },
    { key: "b", ok: false, label: "Camera", hint: "No picture.", fix: { label: "Reopen", run } }]} />);
  expect(screen.getByText("Leader arm").closest("li")!.textContent).toContain("Ready");
  expect(screen.getByText("Camera").closest("li")!.textContent).toContain("Not ready");
  await user.click(screen.getByRole("button", { name: "Reopen" }));
  expect(run).toHaveBeenCalledOnce();
});

test("Progress without a value is indeterminate", () => {
  render(<><Progress label="Copying" value={0.25} /><Progress label="Looking" value={null} /></>);
  expect(screen.getByRole("progressbar", { name: "Copying" }).getAttribute("aria-valuenow")).toBe("25");
  expect(screen.getByRole("progressbar", { name: "Looking" }).hasAttribute("aria-valuenow")).toBe(false);
});

test("Escape closes a Dialog and focus returns", async () => {
  function Sample() {
    const [open, set] = useState(false);
    return <><button onClick={() => set(true)}>Open</button>
      {open && <Dialog title="Sure?" onClose={() => set(false)}>text</Dialog>}</>;
  }
  render(<DialogSafety.Provider value={<button>STOP</button>}><Sample /></DialogSafety.Provider>);
  await user.click(screen.getByText("Open"));
  const dialog = screen.getByRole("dialog", { name: "Sure?" });
  expect(dialog.contains(screen.getByText("STOP"))).toBe(true);
  dialog.dispatchEvent(new Event("cancel", { cancelable: true })); // what the browser sends for Escape
  await vi.waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(document.activeElement?.textContent).toBe("Open");
});

test("Menu closes after a choice, on Escape and on a press elsewhere", async () => {
  const run = vi.fn();
  render(<><Menu label="Control" items={[{ label: "Release", run }]} /><p>elsewhere</p></>);
  const opener = screen.getByRole("button", { name: "Control" });
  await user.click(opener);
  await user.click(screen.getByRole("button", { name: "Release" }));
  expect(run).toHaveBeenCalledOnce();
  expect(screen.queryByText("Release")).toBeNull();
  await user.click(opener);
  await user.keyboard("{Escape}");
  expect(screen.queryByText("Release")).toBeNull();
  expect(document.activeElement).toBe(opener);
  await user.click(opener);
  await user.click(screen.getByText("elsewhere"));
  expect(screen.queryByText("Release")).toBeNull();
});

test("a sticky Toast stays until dismissed", () => {
  vi.useFakeTimers();
  try {
    const [brief, sticky] = [vi.fn(), vi.fn()];
    render(<><Toast tone="ok" text="Saved" onDismiss={brief} /><Toast tone="stop" text="Not stopped" sticky onDismiss={sticky} /></>);
    vi.advanceTimersByTime(60000);
    expect(brief).toHaveBeenCalledOnce();
    expect(sticky).not.toHaveBeenCalled();
    expect(screen.getByRole("alert").textContent).toContain("Not stopped");
  } finally { vi.useRealTimers(); }
});
