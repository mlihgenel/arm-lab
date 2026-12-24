import { readFileSync } from "node:fs";
import { expect, test } from "vitest";
import type { Scene3d } from "../../state/scene3d";
import type { SceneFile } from "./catalog";
import { arranged, describe as describeScene } from "./describe";

const examples = JSON.parse(readFileSync("../tests/fixtures/scene3d.json", "utf8")) as { scene: SceneFile; described: Scene3d }[];

/** Numbers may differ by what the agent rounds away. */
function same(mine: unknown, theirs: unknown, where = ""): void {
  if (typeof theirs === "number") { expect(Math.abs((mine as number) - theirs), `${where}: ${String(mine)} ${theirs}`).toBeLessThan(1e-5); return; }
  if (theirs === null || typeof theirs !== "object") { expect(mine, where).toBe(theirs); return; }
  expect(Object.keys(mine as object).sort(), where).toEqual(Object.keys(theirs).sort());
  for (const [key, value] of Object.entries(theirs)) same((mine as Record<string, unknown>)[key], value, `${where}.${key}`);
}

test("the browser and Python describe a scene alike", () => {
  expect(examples.length).toBeGreaterThan(3);
  for (const { scene, described: { cameras, ...rest } } of examples) {
    expect(Object.keys(cameras!)).toHaveLength(2); // the editor shows none
    same(describeScene("draft", scene), rest, scene.title);
  }
});

test("in the editor everything on the table can be moved, and stands where the draft says", () => {
  const { scene } = examples.find((one) => one.scene.title === "Tidy desk")!;
  const { drawn, places } = arranged(scene);
  expect(drawn.statics.map(({ id }) => id)).toEqual(["table"]);
  expect(drawn.bodies.map(({ id }) => id)).toEqual(["item-tray", "item-block", "item-mug"]);
  expect(places["item-tray"]!.slice(0, 3)).toEqual([0.18, 0.17, 0]);
  expect(places["item-block"]![0]).toBeCloseTo(0.195); // the middle of its area
  expect(places["item-block"]![2]).toBeCloseTo(0.0155); // on the table
  expect(places["item-mug"]).toEqual([0.3, -0.12, 0.0455, 1, 0, 0, 0]);
});
