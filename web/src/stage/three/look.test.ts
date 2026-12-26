import { DirectionalLight, Mesh, MeshBasicMaterial, MeshStandardMaterial, Scene, SpotLight, type Light, type WebGLRenderer } from "three";
import { expect, test } from "vitest";
import type { SceneLight } from "../../state/scene3d";
import { Look, LOOKS } from "./look";

const light: SceneLight = {
  ambient: [0.2, 0.2, 0.2], sky: ["#ffffff", "#000000"],
  sources: [
    { pos: [0.2, 1, 1], to: [0.2, 0, 0], color: [0.6, 0.6, 0.6], shadow: true, width: null },
    { pos: [0.3, 0, 0.5], to: [0.3, 0.1, 0], color: [0.4, 0.2, 0.1], shadow: false, width: 60 },
  ],
};
function stage() {
  const scene = new Scene();
  const look = new Look({} as WebGLRenderer, scene);
  look.rich = false; // no graphics card here
  look.set("light");
  look.shadows(1024);
  const on = () => scene.children.filter((node): node is DirectionalLight | SpotLight => (node instanceof DirectionalLight || node instanceof SpotLight) && node.visible);
  return { scene, look, on };
}

test("the light of a scene takes the place of the panel's, where the scene says", () => {
  const { scene, look, on } = stage();
  const [sun] = on();
  look.setLight(light);
  const [day, lamp] = on();
  expect(on()).toHaveLength(2);
  expect(on()).not.toContain(sun);
  // The arm looks along x and z is up; on the stage y is up.
  const way = day!.position.clone().sub((day as DirectionalLight).target.position).normalize();
  expect(way.toArray().map((part) => Number(part.toFixed(3)))).toEqual([0, 0.707, -0.707]);
  expect(lamp).toBeInstanceOf(SpotLight);
  expect(lamp!.position.toArray()).toEqual([0.3, 0.5, -0]);
  expect((lamp as SpotLight).angle).toBeCloseTo(Math.PI / 6);
  expect([day!.castShadow, lamp!.castShadow]).toEqual([true, false]);
  const count = scene.children.length;
  look.setLight({ ...light, sources: [] });
  expect(on()).toHaveLength(0);
  look.setLight(light); look.setLight(null);
  expect(on()).toEqual([sun]);
  expect(scene.children.length).toBeLessThan(count);
});

test("the floor of the panel does not get dark with the scene", () => {
  const { scene, look } = stage();
  const floor = () => (scene.children.find((node) => node instanceof Mesh) as Mesh).material;
  expect(floor()).toBeInstanceOf(MeshStandardMaterial);
  look.setLight(light);
  expect(floor()).toBeInstanceOf(MeshBasicMaterial);
  expect((floor() as MeshBasicMaterial).color.getHex()).toBe(LOOKS.light.bg);
  look.set("dark");
  expect((floor() as MeshBasicMaterial).color.getHex()).toBe(LOOKS.dark.bg);
  look.setLight(null);
  expect(floor()).toBeInstanceOf(MeshStandardMaterial);
});

test("it stays when the panel gets dark, and shadows end with the graphics", () => {
  const { look, on } = stage();
  look.setLight(light);
  const before = on().map((one: Light) => one.intensity);
  look.set("dark");
  expect(on().map((one: Light) => one.intensity)).toEqual(before);
  look.shadows(0);
  expect(on().some(({ castShadow }) => castShadow)).toBe(false);
  look.shadows(1024);
  expect(on()[0]!.castShadow).toBe(true);
});

test("more light is brighter", () => {
  const { look, on } = stage();
  look.setLight(light);
  const [before] = on();
  const weak = before!.intensity;
  look.setLight({ ...light, sources: [{ ...light.sources[0]!, color: [0.9, 0.9, 0.9] }] });
  expect(on()[0]!.intensity).toBeGreaterThan(weak);
});
