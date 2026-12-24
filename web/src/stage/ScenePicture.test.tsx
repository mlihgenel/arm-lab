import { act, render } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { useDrawnTheme } from "./drawnTheme";
import { forgetPictures, ScenePicture } from "./ScenePicture";
import type { StageRenderer } from "./three/renderer";

const view = vi.hoisted(() => ({ renderer: null as unknown }));
vi.mock("./loadRenderer", () => ({ loadRenderer: async () => view.renderer }));
const drawn = (name: string) => ({ drawn: { scene: name, statics: [], bodies: [] }, places: {} });
let asked: { name: string; done: (url: string | null) => void }[];
const settle = () => act(async () => { await new Promise((done) => setTimeout(done)); });
const urls = () => [...document.querySelectorAll("img")].map((one) => one.getAttribute("src"));

beforeEach(() => {
  forgetPictures();
  asked = [];
  view.renderer = { picture: (scene: { scene: string }) => new Promise((done) => asked.push({ name: scene.scene, done })) } as unknown as StageRenderer;
  useDrawnTheme.setState({ theme: "light" });
});
const picture = (name: string, load = async () => drawn(name)) => <ScenePicture key={name} version={name} load={load} />;

test("pictures are made one after the other and kept", async () => {
  const load = vi.fn(async () => drawn("b"));
  const { unmount } = render(<>{picture("a")}{picture("b", load)}</>);
  await settle();
  expect(asked.map(({ name }) => name)).toEqual(["a"]);
  expect(load).not.toHaveBeenCalled();
  asked[0]!.done("data:a");
  await settle();
  expect(asked.map(({ name }) => name)).toEqual(["a", "b"]);
  asked[1]!.done("data:b");
  await settle();
  expect(urls()).toEqual(["data:a", "data:b"]);
  unmount();
  render(picture("a"));
  await settle();
  expect(urls()).toEqual(["data:a"]);
  expect(asked).toHaveLength(2);
});

test("another version and another theme have their own picture", async () => {
  const { rerender } = render(picture("a"));
  await settle();
  asked[0]!.done("data:a");
  await settle();
  await act(async () => useDrawnTheme.setState({ theme: "dark" }));
  await settle();
  asked[1]!.done("data:dark");
  await settle();
  expect(urls()).toEqual(["data:dark"]);
  rerender(<ScenePicture key="a" version="a2" load={async () => drawn("a2")} />);
  await settle();
  expect(urls()).toEqual([]); // never that of the old version
  expect(asked[2]!.name).toBe("a2");
});

test("what is not shown any more is not drawn, and one that fails does not stop the others", async () => {
  const { rerender } = render(<>{picture("a")}{picture("b")}{picture("c", () => Promise.reject(new Error("gone")))}{picture("d")}</>);
  await settle();
  rerender(<>{picture("a")}{picture("c", () => Promise.reject(new Error("gone")))}{picture("d")}</>);
  asked[0]!.done(null); // the view was shown meanwhile
  await settle();
  expect(asked.map(({ name }) => name)).toEqual(["a", "d"]);
  expect(urls()).toEqual([]);
});

test("without a 3D view there is no empty box", async () => {
  view.renderer = null;
  render(picture("a"));
  await settle();
  expect(document.querySelector("img, [data-picture]")).toBeNull();
});
