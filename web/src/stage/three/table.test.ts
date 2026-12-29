import { Box3, BoxHelper, InstancedMesh, Matrix4, Mesh, MeshStandardMaterial, RepeatWrapping, SRGBColorSpace, Texture, TextureLoader, Vector3 } from "three";
import { afterEach, expect, test, vi } from "vitest";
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

const [flat, ...rest] = scene.statics;
const oak: Scene3d = { ...scene, statics: [{ ...flat!, geoms: [{ ...flat!.geoms[0]!, color: "#c8a47a", surface: "oak" }] }, ...rest] };
const top = (table: Table) => ((table.root.getObjectByName("table")!.children[0] as Mesh).material as MeshStandardMaterial[])[4]!;
afterEach(() => { vi.restoreAllMocks(); });

test("the table has its surface when the picture is there, and its colour until then", () => {
  let arrived = () => {};
  const load = vi.spyOn(TextureLoader.prototype, "load").mockImplementation((_url, done) => {
    const texture = new Texture<HTMLImageElement>();
    arrived = () => done?.(texture);
    return texture;
  });
  const changed = vi.fn();
  const table = new Table(oak, changed);
  expect(load.mock.calls[0]![0]).toBe("/static/assets/table/oak.png");
  expect(top(table).map).toBeNull();
  expect(top(table).color.getHexString()).toBe("c8a47a");
  arrived();
  const { map, color } = top(table);
  expect(changed).toHaveBeenCalledOnce();
  expect(color.getHexString()).toBe("ffffff"); // the picture has the colour
  expect([map!.wrapS, map!.wrapT, map!.colorSpace]).toEqual([RepeatWrapping, RepeatWrapping, SRGBColorSpace]);
  expect(map!.repeat.toArray()).toEqual([0.9, 0.9]); // one picture is a metre wide
  table.setLook("dark");
  expect(top(table).color.getHexString()).not.toBe("ffffff");
  const freed = vi.spyOn(map!, "dispose");
  table.dispose();
  expect(freed).toHaveBeenCalledOnce();
});

test("a picture that comes after the table is gone is thrown away", () => {
  const texture = new Texture<HTMLImageElement>();
  let arrived = () => {};
  vi.spyOn(TextureLoader.prototype, "load").mockImplementation((_url, done) => { arrived = () => done?.(texture); return texture; });
  const changed = vi.fn();
  const table = new Table(oak, changed);
  table.dispose();
  const freed = vi.spyOn(texture, "dispose");
  arrived();
  expect(freed).toHaveBeenCalledOnce();
  expect(changed).not.toHaveBeenCalled();
});

test("a built-in table asks for no picture", () => {
  const load = vi.spyOn(TextureLoader.prototype, "load");
  new Table(scene);
  expect(load).not.toHaveBeenCalled();
});

test("the table of a scene with its own light keeps its colour in the dark look", () => {
  const light = { sources: [], ambient: [1, 1, 1] as [number, number, number], background: ["#ffffff", "#ffffff"] as [string, string] };
  const table = new Table({ ...scene, light });
  const color = () => ((table.root.getObjectByName("table")!.children[0] as Mesh).material as MeshStandardMaterial[])[4]!.color.getHexString();
  table.setLook("dark");
  expect(color()).toBe("f5f5f5");
  table.update(scene);
  expect(color()).not.toBe("f5f5f5");
  table.update({ ...scene, light });
  expect(color()).toBe("f5f5f5");
});

const drawn = (table: Table, name: string) => {
  const mesh = table.root.getObjectByName(name) as InstancedMesh | undefined;
  return Array.from({ length: mesh?.count ?? 0 }, (_, i) => { const at = new Matrix4(); mesh!.getMatrixAt(i, at); return new Vector3().setFromMatrixPosition(at).toArray().map((side) => Number(side.toFixed(3))); });
};
test("where a test worked and missed lies flat on the table, for the person only", () => {
  const table = new Table(scene);
  table.setTries([{ at: [0.2, 0.1], worked: true }, { at: [0.25, -0.1], worked: false }, { at: [0.3, 0], worked: false }]);
  expect(drawn(table, "worked")).toEqual([[0.2, 0.1, 0.002]]);
  expect(drawn(table, "missed")).toEqual([[0.25, -0.1, 0.002], [0.3, 0, 0.002]]);
  expect(table.marks.getObjectByName("missed")).toBeTruthy(); // the group that no camera sees
  const old = table.root.getObjectByName("worked") as InstancedMesh, freed = vi.spyOn(old.geometry, "dispose"), gone = vi.fn();
  old.addEventListener("dispose", gone); // its places are in a buffer of their own
  table.setTries([{ at: [0.2, 0], worked: true }]);
  expect(freed).toHaveBeenCalledOnce();
  expect(gone).toHaveBeenCalledOnce();
  expect(drawn(table, "worked")).toEqual([[0.2, 0, 0.002]]);
  expect(drawn(table, "missed")).toEqual([]);
  table.setTries([]);
  expect(table.root.getObjectByName("worked")).toBeUndefined();
});

test("a changed object has a short outline outside recorded pictures", () => {
  vi.useFakeTimers();
  const table = new Table(scene);
  try {
    table.highlight(["bin"]);
    expect(table.marks.children.filter((one) => one instanceof BoxHelper)).toHaveLength(1);
    vi.advanceTimersByTime(2000);
    expect(table.marks.children.some((one) => one instanceof BoxHelper)).toBe(false);
  } finally { table.dispose(); vi.useRealTimers(); }
});

test("movable body highlight starts its 2 s timer only once the body becomes visible", () => {
  vi.useFakeTimers();
  const moved: Scene3d = {
    ...scene,
    bodies: [{ id: "cube", geoms: [{ shape: "box", size: [0.04, 0.04, 0.04], ...at, color: "#e64033" }] }],
  };
  const changed = vi.fn();
  const table = new Table(moved, changed, scene);
  try {
    // Still disconnected / hidden: 5 seconds pass and the outline must NOT have expired yet
    expect(table.marks.children.filter((one) => one instanceof BoxHelper)).toHaveLength(1);
    vi.advanceTimersByTime(5000);
    expect(table.marks.children.filter((one) => one instanceof BoxHelper)).toHaveLength(1);

    // First pose arrives: outline becomes visible and its 2 s countdown starts now
    table.move({ cube: [0.2, 0, 0.02, 1, 0, 0, 0] });
    const helper = table.marks.children.find((one) => one instanceof BoxHelper)!;
    expect(helper.visible).toBe(true);
    vi.advanceTimersByTime(1900);
    expect(table.marks.children.some((one) => one instanceof BoxHelper)).toBe(true);
    vi.advanceTimersByTime(100);
    expect(table.marks.children.some((one) => one instanceof BoxHelper)).toBe(false);
    expect(changed).toHaveBeenCalled();
  } finally { table.dispose(); vi.useRealTimers(); }
});

test("mixed static and movable highlights time out independently from when each becomes visible", () => {
  vi.useFakeTimers();
  const changed = vi.fn();
  const table = new Table(scene, changed);
  try {
    table.highlight(["bin", "cube"]);
    const helpers = () => table.marks.children.filter((one): one is BoxHelper => one instanceof BoxHelper);
    expect(helpers()).toHaveLength(2);
    expect(helpers().filter((one) => one.visible)).toHaveLength(1);

    // At 2 s, bin clears while hidden cube keeps its helper
    vi.advanceTimersByTime(2000);
    expect(helpers()).toHaveLength(1);
    expect(helpers()[0]!.visible).toBe(false);

    // At 3 s, cube receives its first live pose -> its own 2 s countdown starts now
    vi.advanceTimersByTime(1000);
    table.move({ cube: [0.2, 0, 0.02, 1, 0, 0, 0] });
    expect(helpers()).toHaveLength(1);
    expect(helpers()[0]!.visible).toBe(true);

    vi.advanceTimersByTime(1900);
    expect(helpers()).toHaveLength(1);
    vi.advanceTimersByTime(100);
    expect(helpers()).toHaveLength(0);
  } finally { table.dispose(); vi.useRealTimers(); }
});

test("a hidden highlight that never appears is disposed when the table updates or disposes", () => {
  const table = new Table(scene);
  table.highlight(["cube"]);
  const helper = table.marks.children.find((one): one is BoxHelper => one instanceof BoxHelper)!;
  const freed = vi.spyOn(helper, "dispose");
  // Removing the body in update() disposes its hidden outline
  table.update({ ...scene, bodies: [] });
  expect(freed).toHaveBeenCalledOnce();
  expect(table.marks.children.some((one) => one instanceof BoxHelper)).toBe(false);

  // Dispose also cleans up a never-visible outline
  const table2 = new Table(scene);
  table2.highlight(["cube"]);
  const helper2 = table2.marks.children.find((one): one is BoxHelper => one instanceof BoxHelper)!;
  const freed2 = vi.spyOn(helper2, "dispose");
  table2.dispose();
  expect(freed2).toHaveBeenCalledOnce();
});
