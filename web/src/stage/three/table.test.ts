import { Box3, Mesh, MeshStandardMaterial, Vector3 } from "three";
import { expect, test } from "vitest";
import type { Scene3d } from "../../state/scene3d";
import { Table } from "./table";

const at = { pos: [0, 0, 0], quat: [1, 0, 0, 0] } as { pos: [number, number, number]; quat: [number, number, number, number] };
const scene: Scene3d = {
  scene: "cube",
  statics: [
    { id: "table", ...at, geoms: [{ shape: "box", size: [0.9, 0.9, 0.04], pos: [0.15, 0, -0.02], quat: [1, 0, 0, 0], color: "#f5f5f5" }] },
    { id: "bin", ...at, pos: [0.18, 0.17, 0], geoms: [{ shape: "box", size: [0.1, 0.1, 0.006], pos: [0, 0, 0.003], quat: [1, 0, 0, 0], color: "#3373cc" }] },
  ],
  bodies: [{ id: "cube", geoms: [{ shape: "box", size: [0.03, 0.03, 0.03], ...at, color: "#e64033" }] }],
};
const size = (table: Table, name: string) => new Box3().setFromObject(table.root.getObjectByName(name)!).getSize(new Vector3()).toArray().map((side) => Number(side.toFixed(4)));

test("everything has its size, place and colour", () => {
  const table = new Table(scene);
  expect(size(table, "table")).toEqual([0.9, 0.9, 0.04]);
  expect(size(table, "cube")).toEqual([0.03, 0.03, 0.03]);
  expect(table.root.getObjectByName("bin")!.position.toArray()).toEqual([0.18, 0.17, 0]);
  const cube = table.root.getObjectByName("cube")!.children[0] as Mesh;
  expect((cube.material as MeshStandardMaterial).color.getHexString()).toBe("e64033");
  expect(cube.castShadow && cube.receiveShadow).toBe(true);
});

test("an object is hidden until its place is known, follows it, and says when it moved", () => {
  const table = new Table(scene);
  const cube = table.root.getObjectByName("cube")!;
  expect(cube.visible).toBe(false);
  expect(table.move({ cube: [0.2, -0.05, 0.015, 0, 0, 0, 1] })).toBe(true);
  expect(cube.visible).toBe(true);
  expect(cube.position.toArray()).toEqual([0.2, -0.05, 0.015]);
  expect(cube.quaternion.toArray()).toEqual([0, 0, 1, 0]); // three has w last
  expect(table.move({ cube: [0.2, -0.05, 0.015, 0, 0, 0, 1] })).toBe(false);
  expect(table.move({ other: [0, 0, 0, 1, 0, 0, 0] })).toBe(true); // not told any more
  expect(cube.visible).toBe(false);
  expect(table.move(undefined)).toBe(false);
});

test("a mesh keeps its points, and sharp edges", () => {
  const vertices = [0, 0, 0, 0.1, 0, 0, 0, 0.1, 0, 0, 0, 0.1];
  const table = new Table({ ...scene, bodies: [{ id: "tip", geoms: [{ shape: "mesh", vertices, faces: [0, 2, 1, 0, 1, 3, 0, 3, 2, 1, 2, 3], ...at, color: "#141417" }] }] });
  expect(size(table, "tip")).toEqual([0.1, 0.1, 0.1]);
  const { attributes } = (table.root.getObjectByName("tip")!.children[0] as Mesh).geometry;
  expect(attributes.normal!.count).toBe(12);
});

test("only the table gets darker in the dark look", () => {
  const table = new Table(scene);
  const color = (name: string) => {
    const { material } = table.root.getObjectByName(name)!.children[0] as Mesh;
    return ((Array.isArray(material) ? material[4] : material) as MeshStandardMaterial).color.getHexString();
  };
  const before = [color("table"), color("cube")];
  table.setLook("dark");
  expect(color("table")).not.toBe(before[0]);
  expect(color("cube")).toBe(before[1]);
  table.setLook("light");
  expect(color("table")).toBe(before[0]);
});

test("round things stand upright and have their size", () => {
  const table = new Table({ ...scene, bodies: [
    { id: "can", geoms: [{ shape: "cylinder", width: 0.06, height: 0.1, ...at, color: "#3f9f8c" }] },
    { id: "ball", geoms: [{ shape: "sphere", width: 0.04, ...at, color: "#f0b429" }] },
  ] });
  const [wide, deep, high] = size(table, "can");
  expect(high).toBe(0.1);
  expect(Math.max(wide!, deep!)).toBeCloseTo(0.06, 3);
  expect(size(table, "ball")[2]).toBeCloseTo(0.04, 3);
});
