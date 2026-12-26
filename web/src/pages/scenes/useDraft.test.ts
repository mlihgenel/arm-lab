import { readFileSync } from "node:fs";
import { act } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { json, resetPanel } from "../../test/panel";
import type { SceneFile } from "./catalog";
import { add, change, place, remove, rename, turn, withTable, withTask } from "./draft";
import { draftKey, edits, useDraft } from "./useDraft";

const examples = JSON.parse(readFileSync("../tests/fixtures/scene3d.json", "utf8")) as { scene: SceneFile }[];
const desk = () => structuredClone(examples.find(({ scene }) => scene.title === "Tidy desk")!.scene);
let stored: { scene: SceneFile; revision: string; made_by?: string } | null;
let sent: { path: string; body: { scene: SceneFile; expected: string | null } }[];

beforeEach(() => {
  localStorage.clear();
  resetPanel();
  stored = { scene: desk(), revision: "r1" };
  sent = [];
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    if (init?.method !== "POST") return stored && path === "/api/scenes/desk" ? json({ name: "desk", builtin: false, ...stored }) : path === "/api/scenes" ? json({ scenes: [{ name: "desk" }] }) : json({ ok: false, error: "There is no scene here." }, 404);
    const body = JSON.parse(String(init.body));
    sent.push({ path, body });
    if (path === "/api/scenes/desk/save" && body.expected !== stored?.revision) return json({ ok: false, code: "changed", error: 'The scene "desk" was changed since you opened it' }, 409);
    return json({ ok: true, revision: `r${sent.length + 1}` });
  }));
  edits.close();
});
const open = async () => { await act(() => edits.open("desk")); return now(); };
const now = () => useDraft.getState();
const mugAt = () => now().scene!.objects[1]!.start.x;

test("undo restores every kind of change", async () => {
  await open();
  const steps: [string, (scene: SceneFile) => SceneFile][] = [
    ["move", (scene) => place(scene, "mug", 0.3, 0.1)],
    ["turn", (scene) => turn(scene, "tray", 15)],
    ["size", (scene) => change(scene, "block", { size: [0.04, 0.03, 0.03] })],
    ["name", (scene) => rename(scene, "block", "brick")],
    ["add", (scene) => add(scene, "cup")!.scene],
    ["task", (scene) => withTask(scene, "mug", "cup")],
    ["remove", (scene) => remove(scene, "brick")!],
    ["table", (scene) => withTable(scene, { material: "felt" })],
    ["title", (scene) => ({ ...scene, title: "Other" })],
  ];
  const seen = [now().scene];
  for (const [, step] of steps) { edits.change(step); seen.push(now().scene); }
  expect(new Set(seen.map((scene) => JSON.stringify(scene))).size).toBe(steps.length + 1);
  for (let i = steps.length - 1; i >= 0; i--) { edits.undo(); expect(now().scene, steps[i]![0]).toEqual(seen[i]); }
  expect(now().past).toHaveLength(0);
  edits.undo(); // nothing left
  for (let i = 1; i <= steps.length; i++) { edits.redo(); expect(now().scene).toEqual(seen[i]); }
  edits.undo();
  edits.change((scene) => place(scene, "mug", 0.25, 0.1));
  expect(now().future).toHaveLength(0); // another way was taken
});

test("one drag is one step, and 50 steps are kept", async () => {
  await open();
  for (const x of [0.2, 0.22, 0.24]) edits.change((scene) => place(scene, "mug", x, 0), "drag");
  edits.settle();
  edits.change((scene) => place(scene, "mug", 0.26, 0), "drag");
  expect(now().past).toHaveLength(2);
  edits.undo();
  expect(mugAt()).toBe(0.24);
  edits.undo();
  expect(mugAt()).toBe(0.3);
  edits.change((scene) => scene);
  expect(now().past).toHaveLength(0); // nothing changed
  for (let i = 0; i < 60; i++) edits.change((scene) => ({ ...scene, title: `T${i}` }));
  expect(now().past).toHaveLength(50);
});

test("what is selected goes with what is gone", async () => {
  await open();
  edits.select("mug");
  edits.change((scene) => remove(scene, "mug")!);
  expect(now().selected).toBeNull();
  edits.select("block");
  edits.change((scene) => rename(scene, "block", "brick"));
  edits.select("brick");
  edits.undo();
  expect(now().selected).toBeNull();
});

test("an unsaved draft survives a reload", async () => {
  await open();
  edits.change((scene) => place(scene, "mug", 0.25, 0.1));
  edits.close(); // the page is gone
  expect((await open()).restored).toBe(true);
  expect(mugAt()).toBe(0.25);
  edits.discard();
  expect(mugAt()).toBe(0.3);
  expect(localStorage.getItem(draftKey("desk"))).toBeNull();
});

test("a draft that cannot be read is left out", async () => {
  for (const bad of ["{", "null", '{"revision":"r1","scene":{"title":"x"}}', '{"revision":1,"scene":{}}']) {
    localStorage.setItem(draftKey("desk"), bad);
    edits.close();
    expect((await open()).scene).toEqual(desk());
    expect(now().restored).toBe(false);
  }
});

test("saving sends what was opened, and nothing is unsaved then", async () => {
  await open();
  expect(now().dirty).toBe(false);
  edits.change((scene) => place(scene, "mug", 0.25, 0.1));
  expect(now().dirty).toBe(true);
  expect(await edits.save()).toBe(true);
  expect(sent[0]!.body.expected).toBe("r1");
  expect(now()).toMatchObject({ dirty: false, revision: "r2" });
  expect(localStorage.getItem(draftKey("desk"))).toBeNull();
  edits.undo(); // also after saving
  expect(now().dirty).toBe(true);
});

test("what is changed while it is saved is still unsaved", async () => {
  await open();
  edits.change((scene) => place(scene, "mug", 0.25, 0.1));
  const saving = edits.save();
  edits.change((scene) => place(scene, "mug", 0.2, 0.1));
  await saving;
  expect(now()).toMatchObject({ dirty: true, revision: "r2" });
  expect(localStorage.getItem(draftKey("desk"))).toContain("r2");
});

test("a change by another tab is not overwritten", async () => {
  await open();
  edits.change((scene) => place(scene, "mug", 0.25, 0.1));
  stored = { scene: { ...desk(), title: "Theirs" }, revision: "r9" };
  expect(await edits.save()).toBe(false);
  expect(now().conflict).toBe(true);
  expect(mugAt()).toBe(0.25); // the own work is still there
  expect(await edits.saveCopy()).toBe("tidy-desk");
  expect(sent.at(-1)).toMatchObject({ path: "/api/scenes/tidy-desk/save", body: { expected: null } });
  await open();
  await act(() => edits.takeStored());
  expect(now()).toMatchObject({ conflict: false, dirty: false, revision: "r9" });
  expect(now().scene!.title).toBe("Theirs");
});

test("a copy is saved once, and one that is refused can be tried again", async () => {
  await open();
  const [first, second] = [edits.saveCopy(), edits.saveCopy()];
  expect(await second).toBeNull();
  expect(await first).toBe("tidy-desk");
  expect(sent).toHaveLength(1);
  vi.stubGlobal("fetch", vi.fn(async () => json({ ok: false, error: "The disk is full." }, 500)));
  expect(await edits.saveCopy()).toBeNull();
  expect(now().saving).toBe(false);
});

test("a draft of an older version says so before it is saved", async () => {
  await open();
  edits.change((scene) => place(scene, "mug", 0.25, 0.1));
  edits.close();
  stored = { scene: { ...desk(), title: "Theirs" }, revision: "r9" };
  expect((await open()).conflict).toBe(true);
  expect(mugAt()).toBe(0.25);
});

test("a scene that is gone says so", async () => {
  stored = null;
  expect((await open()).failed).toBe("There is no scene here.");
});

test("an answer that comes after the page was left changes nothing", async () => {
  const late = edits.open("desk");
  edits.close();
  await late;
  expect(now().scene).toBeNull();
});

test("a version that an AI app saves is shown at once, and Undo goes back", async () => {
  await open();
  stored = { scene: place(desk(), "mug", 0.22, 0.1), revision: "r9", made_by: "Claude" };
  await act(() => edits.follow());
  expect(mugAt()).toBe(0.22);
  expect(now()).toMatchObject({ revision: "r9", dirty: false, conflict: false, by: "Claude", news: true });
  edits.undo();
  expect(mugAt()).toBe(desk().objects[1]!.start.x);
  expect(now()).toMatchObject({ dirty: true, news: false });
  expect(await edits.save()).toBe(true);
  expect(sent.at(-1)!.body.expected).toBe("r9"); // over the version that was seen
});

test("a new version does not take the unsaved work, and is shown once that is undone", async () => {
  await open();
  edits.change((scene) => place(scene, "mug", 0.25, 0.1));
  stored = { scene: { ...desk(), title: "Theirs" }, revision: "r9", made_by: "Claude" };
  await act(() => edits.follow());
  expect(now()).toMatchObject({ conflict: true, dirty: true, revision: "r1", by: "Claude" });
  expect(mugAt()).toBe(0.25);
  edits.undo();
  await act(() => edits.follow());
  expect(now()).toMatchObject({ conflict: false, dirty: false, revision: "r9" });
  expect(now().scene!.title).toBe("Theirs");
});

test("nothing new is said while a thing is dragged, saved, or when the answer is an old one", async () => {
  await open();
  await act(() => edits.follow());
  expect(now().news).toBe(false);
  edits.change((scene) => place(scene, "mug", 0.25, 0.1), "drag");
  const theirs = { scene: { ...desk(), title: "Theirs" }, revision: "r9" };
  stored = theirs;
  await act(() => edits.follow());
  expect(now().conflict).toBe(false); // the question waits for the drop
  stored = { scene: desk(), revision: "r1" };
  const old = edits.follow(); // asked before the save, answered after it
  expect(await edits.save()).toBe(true);
  await act(() => old);
  expect(mugAt()).toBe(0.25);
  expect(now()).toMatchObject({ dirty: false, conflict: false, news: false });
  stored = null;
  await act(() => edits.follow());
  expect(now().failed).toBe(""); // what is on the screen stays
});
