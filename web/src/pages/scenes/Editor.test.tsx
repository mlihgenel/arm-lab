import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { text } from "../../text/en";
import { button, desk, details, examples, mug, net, openDesk, scene, show, things } from "../../test/editor";
import { view } from "../../test/stage";
import { json, resetPanel } from "../../test/panel";
import { edits, useDraft } from "./useDraft";

vi.mock("../../stage/loadRenderer", async () => (await import("../../test/stage")).stage);
beforeEach(openDesk);

test("the things are listed with their part in the task, and one is selected here or in the view", async () => {
  await show();
  expect(things().getByRole("button", { name: "block, is moved" })).toBeTruthy();
  expect(things().getByRole("button", { name: "tray, it goes in here" })).toBeTruthy();
  await userEvent.click(things().getByRole("button", { name: "mug" }));
  expect(details().getByRole("heading", { name: "Can" })).toBeTruthy();
  await waitFor(() => expect(view.drawn!.selected).toBe("item-mug"));
  await act(async () => view.hands!.pick("item-block"));
  expect(details().getByRole("heading", { name: "Block" })).toBeTruthy();
  expect(view.drawn!.area).toEqual({ x: [0.13, 0.26], y: [-0.13, 0.06] });
  await act(async () => view.hands!.pick(null));
  expect(details().getByRole("heading", { name: "Task" })).toBeTruthy();
});

test("what is pulled in the view moves, is one step, and is drawn", async () => {
  await show();
  await waitFor(() => expect(view.hands).toBeTruthy());
  await act(async () => { view.hands!.pick("item-mug"); view.hands!.drag("item-mug", 0.25, 0.1); view.hands!.drag("item-mug", 0.2, 0.1); view.hands!.drop(); });
  expect(mug().start).toMatchObject({ x: 0.2, y: 0.1 });
  expect(view.drawn!.places["item-mug"]!.slice(0, 2)).toEqual([0.2, 0.1]);
  expect(screen.getByText("Unsaved changes")).toBeTruthy();
  await userEvent.click(button("Undo"));
  expect(mug().start.x).toBe(0.3);
  expect(screen.getByText("Saved")).toBeTruthy();
});

test("keys move, turn, remove and undo what is selected, but not while a person writes", async () => {
  await show();
  await userEvent.click(things().getByRole("button", { name: "mug" }));
  await userEvent.keyboard("{ArrowUp}{ArrowRight}");
  expect(mug().start).toMatchObject({ x: 0.305, y: -0.125 });
  await userEvent.keyboard("r");
  expect(mug().start.turn).toBe(15);
  fireEvent.keyDown(document.body, { key: "z", metaKey: true });
  expect(mug().start.turn).toBe(0);
  fireEvent.keyDown(document.body, { key: "Z", metaKey: true, shiftKey: true });
  expect(mug().start.turn).toBe(15);
  const name = details().getByLabelText("Name");
  await userEvent.type(name, "r{Backspace}{ArrowUp}");
  expect(mug()).toMatchObject({ start: { x: 0.305, turn: 15 } });
  await userEvent.click(things().getByRole("button", { name: "mug" }));
  await userEvent.keyboard("{Delete}");
  expect(scene().objects.map(({ id }) => id)).toEqual(["block"]);
  expect(details().getByRole("heading", { name: "Task" })).toBeTruthy(); // nothing is selected now
});

test("Space is the emergency stop here too", async () => {
  await show();
  await userEvent.click(things().getByRole("button", { name: "mug" }));
  await userEvent.keyboard(" ");
  expect(net.posted.map(({ path }) => path)).toContain("/api/estop");
});

test("values are typed in centimetres, and a wrong one changes nothing", async () => {
  await show();
  await userEvent.click(things().getByRole("button", { name: "mug" }));
  const field = (label: string) => details().getByLabelText(label);
  await userEvent.clear(field("Diameter"));
  await userEvent.type(field("Diameter"), "5.5");
  expect(mug().size).toEqual([0.055, 0.055, 0.09]);
  await userEvent.clear(field("Forward"));
  await userEvent.type(field("Forward"), "21.7");
  expect(mug().start.x).toBe(0.217); // as it was typed
  await userEvent.clear(field("Height"));
  await userEvent.type(field("Height"), "99");
  expect(mug().size![2]).toBe(0.09);
  expect(details().getByText(text.ui.range(1, 30))).toBeTruthy();
  expect(details().getByText("The simulated gripper lifts more than the real one.")).toBeTruthy();
});

test("a new name goes everywhere, and a taken one is refused", async () => {
  await show();
  await userEvent.click(things().getByRole("button", { name: /^block/ }));
  const name = () => details().getByLabelText("Name");
  await userEvent.clear(name());
  await userEvent.type(name(), "mug");
  expect(details().getByText("Something has this name already.")).toBeTruthy();
  await userEvent.clear(name());
  await userEvent.type(name(), "brick{Enter}");
  expect(scene().task).toEqual({ put: "brick", in: "tray", text: "Put the brick in the tray" });
  expect(things().getByRole("button", { name: "brick, is moved" }).getAttribute("aria-pressed")).toBe("true");
});

test("something is added, and becomes what the arm moves", async () => {
  await show();
  await userEvent.click(button("Add"));
  await userEvent.click(button("Ball"));
  expect(things().getByRole("button", { name: /^ball/ }).getAttribute("aria-pressed")).toBe("true");
  await userEvent.click(button("Move this one"));
  expect(scene().task).toMatchObject({ put: "ball", text: "Put the ball in the tray" });
});

test("what is hardly in reach says so", async () => {
  await show();
  await waitFor(() => expect(view.hands).toBeTruthy());
  await act(async () => { view.hands!.pick("item-mug"); view.hands!.drag("item-mug", 0.5, 0.3); view.hands!.drop(); });
  expect(things().getByRole("button", { name: "mug, hardly in reach" })).toBeTruthy();
  expect(details().getByText(/hardly gets there/)).toBeTruthy();
  expect(view.drawn!.far).toBe(true);
});

test("the reason for each check problem selects its object", async () => {
  const problems = [
    { code: "reach", object: "block", message: "The arm does not get to it.", blocking: true },
    { code: "target", object: "tray", message: "The arm does not get over it.", blocking: true },
    { code: "speed", object: null, message: "This computer is too slow.", blocking: false },
  ];
  net.replies["/api/scenes/check"] = () => json({ ok: true, report: { ok: false, problems, picture: "AAAA" } });
  await show();
  await userEvent.click(button("Check"));
  expect(net.posted.at(-1)!.body).toEqual({ scene: desk }); // the draft, saved or not
  expect(await details().findByText("The task cannot be done")).toBeTruthy();
  for (const { object } of problems.slice(0, 2)) {
    await userEvent.click(details().getByRole("button", { name: new RegExp(`^${object}: `) }));
    expect(useDraft.getState().selected).toBe(object);
  }
  expect(details().queryByRole("button", { name: /too slow/ })).toBeNull();
  expect(details().getByText(/too slow/)).toBeTruthy();
  expect(details().queryByText("Changed since this check.")).toBeNull();
  await act(async () => edits.change((now) => ({ ...now, title: "Other" })));
  expect(details().getByText("Changed since this check.")).toBeTruthy();
});

test("Try it saves, chooses the scene and opens Operate", async () => {
  await show();
  await act(async () => edits.change((now) => ({ ...now, title: "Other" })));
  await userEvent.click(button("Try it"));
  await waitFor(() => expect(location.hash).toBe("#/operate"));
  expect(net.posted.map(({ path }) => path)).toEqual(["/api/scenes/desk/save", "/api/cmd"]);
  expect(net.posted[1]!.body).toMatchObject({ type: "sim_scene", args: { scene: "desk" } });
});

test("Try it does not run an older version when saving is refused", async () => {
  await show();
  net.replies["/api/scenes/desk/save"] = () => json({ ok: false, code: "changed", error: "changed" }, 409);
  await act(async () => edits.change((now) => ({ ...now, title: "Other" })));
  await userEvent.click(button("Try it"));
  const dialog = within(await screen.findByRole("dialog"));
  expect(net.posted.map(({ path }) => path)).toEqual(["/api/scenes/desk/save"]);
  await userEvent.click(dialog.getByRole("button", { name: "Save mine as a copy" }));
  await waitFor(() => expect(location.hash).toBe("#/scenes/edit/other"));
});

test("Try it stays when something was changed while it saved", async () => {
  await show();
  let answer: (reply: Response) => void = () => {};
  net.replies["/api/scenes/desk/save"] = () => new Promise((done) => { answer = done; });
  await act(async () => edits.change((now) => ({ ...now, title: "Other" })));
  await userEvent.click(button("Try it"));
  await act(async () => edits.change((now) => ({ ...now, title: "Newest" })));
  await act(async () => answer(json({ ok: true, revision: "r2" })));
  expect(net.posted.map(({ path }) => path)).toEqual(["/api/scenes/desk/save"]); // an older version is not run
  expect(location.hash).toBe("#/scenes/edit/desk");
  expect(screen.getByText("Unsaved changes")).toBeTruthy();
});

test("two quick presses save one copy", async () => {
  await show();
  net.replies["/api/scenes/desk/save"] = () => json({ ok: false, code: "changed", error: "changed" }, 409);
  await act(async () => edits.change((now) => ({ ...now, title: "Other" })));
  await userEvent.click(button("Save"));
  const dialog = within(await screen.findByRole("dialog"));
  const copy = dialog.getByRole("button", { name: "Save mine as a copy" });
  fireEvent.click(copy);
  fireEvent.click(copy);
  await waitFor(() => expect(location.hash).toBe("#/scenes/edit/other"));
  expect(net.posted.filter(({ path }) => path !== "/api/scenes/desk/save").map(({ path }) => path)).toEqual(["/api/scenes/other/save"]);
});

test("a scene without a title is neither saved nor checked, and says why", async () => {
  await show();
  await userEvent.clear(details().getByLabelText("Title"));
  expect(button("Save").disabled && button("Check").disabled && button("Try it").disabled).toBe(true);
  expect(screen.getAllByText("The scene needs a title.").length).toBeGreaterThan(0);
});

test("without control the scene can be changed but not saved", async () => {
  await show({ operator: false });
  await act(async () => edits.change((now) => ({ ...now, title: "Other" })));
  expect(button("Save").disabled).toBe(true);
  expect(screen.getAllByText(text.why.control).length).toBeGreaterThan(0);
});

test("the page is left with unsaved changes, and the card says so", async () => {
  await show();
  await act(async () => edits.change((now) => ({ ...now, title: "Other" })));
  await userEvent.click(button("All scenes"));
  await act(async () => { window.dispatchEvent(new HashChangeEvent("hashchange")); });
  const card = within(await screen.findByRole("article", { name: "Tidy desk" }));
  expect(card.getByText("Unsaved changes")).toBeTruthy();
  await userEvent.click(card.getByRole("button", { name: "Edit" }));
  await act(async () => { window.dispatchEvent(new HashChangeEvent("hashchange")); });
  expect(await screen.findByText("These changes were not saved last time.")).toBeTruthy();
  await userEvent.click(button("Discard them"));
  expect(scene().title).toBe("Tidy desk");
});

test("a new scene takes three steps and opens in the editor", async () => {
  location.hash = "#/scenes";
  resetPanel({ state: "DISCONNECTED", sim: true, sim_scene: "cube" });
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "New scene" }));
  const dialog = within(await screen.findByRole("dialog"));
  await userEvent.selectOptions(dialog.getByLabelText("Surface"), "Felt");
  await userEvent.click(dialog.getByRole("button", { name: "Next" }));
  await userEvent.selectOptions(dialog.getByLabelText("What does the arm move?"), "Pencil");
  await userEvent.selectOptions(dialog.getByLabelText("Where does it go?"), "Cup");
  await userEvent.click(dialog.getByRole("button", { name: "Next" }));
  expect((dialog.getByLabelText("Title") as HTMLInputElement).value).toBe("Pencil in the cup");
  await userEvent.clear(dialog.getByLabelText("Title"));
  await userEvent.type(dialog.getByLabelText("Title"), "Kalemi bardağa koy");
  await userEvent.click(dialog.getByRole("button", { name: "Create" }));
  await waitFor(() => expect(location.hash).toBe("#/scenes/edit/kalemi-bardaga-koy"));
  const { path, body } = net.posted.find((one) => one.path.endsWith("/save"))!;
  expect(path).toBe("/api/scenes/kalemi-bardaga-koy/save");
  expect(body).toMatchObject({ expected: null, scene: { title: "Kalemi bardağa koy", table: { material: "felt" }, task: { put: "pencil", in: "cup" } } });
});

test("what an AI app changes is seen without loading the page again", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    await show();
    net.replies["/api/scenes/desk"] = () => json({ name: "desk", builtin: false, revision: "r7", made_by: "Claude", scene: { ...desk, objects: desk.objects.filter(({ id }) => id !== "mug") } });
    await act(async () => { await vi.advanceTimersByTimeAsync(2100); });
    expect(things().queryByRole("button", { name: "mug" })).toBeNull();
    expect(screen.getByText("Claude changed this scene")).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();
    await userEvent.setup({ advanceTimers: vi.advanceTimersByTime }).click(button("Undo"));
    expect(things().getByRole("button", { name: "mug" })).toBeTruthy();
    expect(screen.queryByText("Claude changed this scene")).toBeNull();
  } finally { vi.useRealTimers(); }
});

const bench = examples.find(({ scene: one }) => one.title === "Workbench")!.scene;

test("something made of parts can be made larger, and says that it has parts", async () => {
  net.replies["/api/scenes/desk"] = () => json({ name: "desk", builtin: false, revision: "r1", scene: bench });
  await show();
  await userEvent.click(things().getByRole("button", { name: /^hammer/ }));
  expect(details().getByText(/Made of 3 parts/)).toBeTruthy();
  expect(details().queryByLabelText("Height")).toBeNull();
  await userEvent.clear(details().getByLabelText("Longest side"));
  await userEvent.type(details().getByLabelText("Longest side"), "15");
  expect(view.drawn!.drawn.bodies.find(({ id }) => id === "item-hammer")!.geoms).toHaveLength(3);
  expect(scene().objects[0]!.parts![0]!.size[0]).toBeGreaterThan(0.12);
});

test("something can be made to stay in its place, but not what the arm moves", async () => {
  await show();
  await userEvent.click(things().getByRole("button", { name: "mug" }));
  await userEvent.click(details().getByRole("checkbox", { name: "Stays in its place" }));
  expect(mug().fixed).toBe(true);
  expect(details().queryByRole("radiogroup", { name: "Starts" })).toBeNull();
  expect(details().queryByRole("button", { name: "Move this one" })).toBeNull();
  await userEvent.click(details().getByRole("checkbox", { name: "Stays in its place" }));
  expect(mug().fixed).toBeUndefined();
  await userEvent.click(things().getByRole("button", { name: /^block/ }));
  expect((details().getByRole("checkbox", { name: "Stays in its place" }) as HTMLInputElement).disabled).toBe(true);
});

test("the table gets a colour of its own and loses it again", async () => {
  await show();
  await userEvent.click(details().getByRole("checkbox", { name: "Own colour" }));
  fireEvent.change(details().getByLabelText("Colour of the table"), { target: { value: "#203040" } });
  expect(scene().table.color).toBe("#203040");
  expect(view.drawn!.drawn.statics[0]!.geoms[0]).toMatchObject({ color: "#203040" });
  await userEvent.click(details().getByRole("checkbox", { name: "Own colour" }));
  expect(scene().table).toEqual(desk.table);
});
