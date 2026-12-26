import { create } from "zustand";
import { api, ApiError } from "../../api/http";
import { notify } from "../../state/panel";
import { forgetDraft, loadScenes, draftKey, sceneNames } from "../../state/scenes";
import type { SceneFile } from "./catalog";
import { fileName, find } from "./draft";
import { lampsOf } from "./light";

export { draftKey };
const STEPS = 50;
const HELD = ["drag", "stretch", "hang", "aim"]; // something is in the hand

interface State {
  name: string; scene: SceneFile | null; stored: SceneFile | null; revision: string;
  past: SceneFile[]; future: SceneFile[]; tag: string; // what the last step was: more of the same is one step
  selected: string | null; lamp: number | null; // a thing or a lamp, never both
  dirty: boolean; saving: boolean; failed: string;
  restored: boolean; // from before, not saved then
  conflict: boolean; // somebody else saved another version
  by: string | null; // the AI app that saved that version, or the one that is shown
  news: boolean; // a version of somebody else came while the page was open, and nothing was done since
}
const empty: State = {
  name: "", scene: null, stored: null, revision: "", past: [], future: [], tag: "", selected: null, lamp: null, dirty: false, saving: false, failed: "",
  restored: false, conflict: false, by: null, news: false,
};
/** The scene that is edited, saved or not. */
export const useDraft = create<State>(() => empty);
const get = useDraft.getState;
const set = useDraft.setState;
const equal = (one: unknown, other: unknown) => JSON.stringify(one) === JSON.stringify(other);
const load = (name: string) => api<{ scene: SceneFile; revision: string; made_by?: string | null }>(`/api/scenes/${encodeURIComponent(name)}`);
const store = (name: string, scene: SceneFile, expected: string | null) =>
  api<{ revision: string }>(`/api/scenes/${encodeURIComponent(name)}/save`, { method: "POST", body: { scene, expected } });

/** What this browser kept. It may be from another version of the panel, or changed by hand. */
function kept(name: string): { scene: SceneFile; revision: string } | null {
  try {
    const { scene, revision } = JSON.parse(localStorage.getItem(draftKey(name)) ?? "");
    const whole = typeof revision === "string" && scene.version === 1 && scene.table.size.length === 2 && scene.cameras.scene
      && scene.objects.length && scene.containers.length && find(scene, scene.task.put) && find(scene, scene.task.in);
    return whole ? { scene, revision } : null;
  } catch { return null; }
}
/** Shows this scene, and keeps it in the browser while it is not saved. */
function show(scene: SceneFile, more: Partial<State> = {}) {
  const { stored, revision, name, selected, lamp } = { ...get(), ...more };
  const dirty = !equal(scene, stored);
  set({ news: false, ...more, scene, dirty, selected: find(scene, selected) ? selected : null, lamp: lamp !== null && lampsOf(scene)[lamp] ? lamp : null });
  if (!dirty) return forgetDraft(name);
  try { localStorage.setItem(draftKey(name), JSON.stringify({ scene, revision })); } catch { /* storage unavailable */ }
}

export const edits = {
  async open(name: string) {
    set({ ...empty, name });
    try {
      const { scene, revision, made_by: by = null } = await load(name);
      if (get().name !== name) return;
      const draft = kept(name);
      const mine = draft && !equal(draft.scene, scene) ? draft : null;
      show(mine?.scene ?? scene, { stored: scene, revision: mine?.revision ?? revision, restored: mine !== null, conflict: mine !== null && mine.revision !== revision, by });
    } catch (error) { if (get().name === name) set({ failed: (error as Error).message }); }
  },
  close() { set(empty); },
  /** Show what somebody else saved meanwhile, such as an AI app. Unsaved work stays, and the page asks. */
  async follow() {
    const before = get();
    if (!before.scene || before.saving) return;
    let found: Awaited<ReturnType<typeof load>>;
    try { found = await load(before.name); } catch { return; } // asked again; what is shown stays
    const { name, scene, revision, saving, dirty, conflict, by: known, tag, past } = get();
    if (!scene || name !== before.name || revision !== before.revision || saving || found.revision === revision || HELD.includes(tag)) return;
    const by = found.made_by ?? null;
    if (dirty && !equal(scene, found.scene)) {
      if (!conflict || by !== known) set({ conflict: true, by });
    } else show(found.scene, { stored: found.scene, revision: found.revision, by, news: true, restored: false, conflict: false, past: [...past, scene].slice(-STEPS), future: [], tag: "" });
  },
  select(id: string | null) { set({ selected: id, lamp: null, tag: "" }); },
  selectLamp(lamp: number | null) { set({ selected: null, lamp, tag: "" }); },

  /** `tag`: more changes with the same one are undone together, until `settle`. */
  change(step: (scene: SceneFile) => SceneFile, tag = "") {
    const { scene, past, tag: before } = get();
    if (!scene) return;
    const next = step(scene);
    if (equal(next, scene)) return;
    const more = tag !== "" && tag === before;
    show(next, { tag, past: more ? past : [...past, scene].slice(-STEPS), future: [] });
  },
  settle() { if (get().tag) set({ tag: "" }); },
  undo() {
    const { scene, past, future } = get();
    if (scene && past.length) show(past.at(-1)!, { past: past.slice(0, -1), future: [scene, ...future], tag: "" });
  },
  redo() {
    const { scene, past, future } = get();
    if (scene && future.length) show(future[0]!, { past: [...past, scene], future: future.slice(1), tag: "" });
  },
  discard() { const { stored, conflict } = get(); if (stored && !conflict) show(stored, { past: [], future: [], tag: "", restored: false }); },

  /** True when the agent has what is on the screen. Never over a version that this page has not seen. */
  async save(): Promise<boolean> {
    const { name, scene, revision, saving, dirty } = get();
    if (!scene || saving) return false;
    if (!dirty) return true;
    set({ saving: true });
    try {
      const saved = await store(name, scene, revision);
      void loadScenes();
      if (get().name === name) show(get().scene!, { stored: scene, revision: saved.revision, restored: false, conflict: false });
      return get().name === name && !get().dirty; // something may have changed meanwhile
    } catch (error) {
      if (error instanceof ApiError && error.code === "changed") set({ conflict: true, by: null });
      else notify({ text: (error as Error).message, source: "scenes" });
      return false;
    } finally { if (get().name === name) set({ saving: false }); }
  },
  /** Under a name of its own; the name, or null. */
  async saveCopy(): Promise<string | null> {
    const { scene, name, saving } = get();
    if (!scene || saving) return null;
    set({ saving: true });
    const made = await createScene(scene);
    if (get().name === name) set({ saving: false });
    if (made) forgetDraft(name);
    return made;
  },
  async takeStored() {
    const { name } = get();
    forgetDraft(name);
    await edits.open(name);
  },
};

/** Store a new scene under a free name made from its title; the name, or null after a refusal. */
export async function createScene(scene: SceneFile): Promise<string | null> {
  const taken = sceneNames();
  for (let tries = 0; ; tries++) {
    const name = fileName(scene.title, taken);
    try {
      await store(name, scene, null);
      await loadScenes();
      return name;
    } catch (error) {
      if (error instanceof ApiError && error.code === "changed" && tries < 20) { taken.push(name); continue; } // somebody has it
      notify({ text: (error as Error).message, source: "scenes" });
      return null;
    }
  }
}
