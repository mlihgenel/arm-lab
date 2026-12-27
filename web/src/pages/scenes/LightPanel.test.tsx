import { act, fireEvent } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { button, desk, details, openDesk, scene, show, slide, things } from "../../test/editor";
import { view } from "../../test/stage";

vi.mock("../../stage/loadRenderer", async () => (await import("../../test/stage")).stage);
beforeEach(openDesk);

const lights = () => scene().light!.sources!;

test("the light is chosen and dimmed, and there is no daylight", async () => {
  await show();
  const look = (name: string) => userEvent.selectOptions(details().getByRole("combobox", { name: "Light" }), name);
  await look("Warm");
  expect(view.drawn!.drawn.light!.sources).toHaveLength(2);
  slide("Brightness", 50);
  expect(scene().light).toEqual({ level: 0.5 });
  await look("Own");
  expect(lights()).toHaveLength(2);
  expect(scene().light!.level).toBe(0.5);
  await look("Studio");
  expect(scene()).toEqual(desk);
  expect(document.body.textContent).not.toMatch(/daylight|sky|dusk/i);
});

test("lamps are switched off and on in the list, also those of a ready light", async () => {
  await show();
  const lamp = (n: number) => things().getByRole("switch", { name: `Lamp ${n} is on` }) as HTMLInputElement;
  expect([lamp(1).checked, lamp(2).checked]).toEqual([true, true]);
  expect(view.drawn!.lamps).toEqual([]); // nothing in the way while nobody touched the light
  await userEvent.click(lamp(2));
  expect(lights().map(({ enabled }) => enabled)).toEqual([true, false]);
  expect(view.drawn!.drawn.light!.sources).toHaveLength(1);
  expect(view.drawn!.lamps.map(({ enabled }) => enabled)).toEqual([true, false]);
  await userEvent.click(lamp(2));
  expect(view.drawn!.drawn.light!.sources).toHaveLength(2);
});

test("a lamp is added, pulled in the view, aimed, changed and removed", async () => {
  await show();
  await userEvent.click(things().getByRole("button", { name: "Add a lamp" }));
  expect(details().getByRole("heading", { name: "Lamp 3" })).toBeTruthy();
  expect(view.drawn!.lamp).toBe(2);
  await act(async () => { view.hands!.hang(2, 0.1, 0.3, 0.5); view.hands!.hang(2, 0.1, 0.4, 0.5); view.hands!.aim(2, 0.3, 0.1); view.hands!.drop(); });
  expect(lights()[2]).toMatchObject({ from: [0.1, 0.4, 0.5], to: [0.3, 0.1, 0] });
  expect((details().getByLabelText("Above the table") as HTMLInputElement).value).toBe("50");
  await userEvent.clear(details().getByLabelText("Above the table"));
  await userEvent.type(details().getByLabelText("Above the table"), "70");
  expect(lights()[2]!.from).toEqual([0.1, 0.4, 0.7]);
  slide("Width of the light", 40);
  slide("Strength", 150);
  expect(lights()[2]).toMatchObject({ width: 40, level: 1.5 });
  await userEvent.click(details().getByRole("checkbox", { name: "Casts shadows" }));
  expect(lights()[2]!.shadow).toBe(false);
  await act(async () => view.hands!.lamp(0));
  expect(details().getByRole("heading", { name: "Lamp 1" })).toBeTruthy();
  await act(async () => view.hands!.pick("item-mug"));
  expect(view.drawn!.lamp).toBeNull();
  await userEvent.click(things().getByRole("button", { name: "Lamp 3" }));
  expect(view.drawn!.selected).toBeNull();
  fireEvent.keyDown(window, { key: "ArrowUp" });
  expect(lights()[2]!.from[0]).toBeCloseTo(0.11);
  fireEvent.keyDown(window, { key: "Delete" });
  expect(lights()).toHaveLength(2);
  expect(details().getByRole("heading", { name: "Task" })).toBeTruthy(); // nothing is chosen
});

test("a value that was refused does not stay for the next lamp or thing", async () => {
  await show();
  await userEvent.click(things().getByRole("button", { name: "Lamp 1" }));
  const high = () => (details().getByLabelText("Above the table") as HTMLInputElement).value;
  fireEvent.change(details().getByLabelText("Above the table"), { target: { value: "999" } });
  await userEvent.click(things().getByRole("button", { name: "Lamp 2" }));
  expect(high()).not.toBe("999");
  await act(async () => view.hands!.pick("item-block"));
  const [first] = details().getAllByLabelText("Forward");
  fireEvent.change(first!, { target: { value: "999" } });
  await act(async () => view.hands!.pick("item-mug"));
  expect((details().getAllByLabelText("Forward")[0] as HTMLInputElement).value).not.toBe("999");
});

test("many small steps of a slider are one step back", async () => {
  await show();
  for (const value of [90, 80, 70]) slide("Brightness", value);
  fireEvent.blur(details().getByLabelText("Brightness"));
  slide("Brightness", 60);
  await userEvent.click(button("Undo"));
  expect(scene().light!.level).toBe(0.7);
  await userEvent.click(button("Undo"));
  expect(scene()).toEqual(desk);
});
