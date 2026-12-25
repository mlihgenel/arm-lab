import { useEffect } from "react";
import { create } from "zustand";
import { api, ApiError } from "../api/http";
import { text } from "../text/en";
import { usePanel, useStatus } from "./panel";
import { loadDatasets } from "./recording";

export interface Values {
  "datasets.write_root": string; "datasets.read_roots": string[]; "loop.record_hz": number; "record.streaming_encode": boolean;
  "preview.fps": number; "preview.width": number; "preview.quality": number; "preview.during_recording": string;
}
export type Key = keyof Values;
export interface TrashEntry { entry: string; name: string; deleted_at: string; bytes: number }
export interface SettingsData {
  device: {
    editable: boolean; reason: string | null; path: string | null; revision: string | null; changed_on_disk?: boolean; teleop_hz: number; vcodec: string | null;
    values: Values; fields: Record<Key, { needs: "live" | "reconnect"; locked: string | null }>;
  };
  storage: { root: string; free_bytes: number | null; trash: TrashEntry[] };
  training: { revision: string | null; max_job_usd: string | null; error: string | null };
  targets: { name: string; ssh: string }[];
  safety: { estop_mode?: string; temperature_c?: Limits; voltage_v?: Record<string, Limits | undefined> };
}
export interface Limits { warn?: number; stop?: number }
export const SECTIONS = {
  storage: ["datasets.write_root", "datasets.read_roots"],
  recording: ["loop.record_hz", "record.streaming_encode"],
  picture: ["preview.fps", "preview.width", "preview.quality", "preview.during_recording"],
} as const satisfies Record<string, readonly Key[]>;
export type Section = keyof typeof SECTIONS;
export const sectionOf = (key: Key) => (Object.keys(SECTIONS) as Section[]).find((section) => (SECTIONS[section] as readonly Key[]).includes(key))!;
type Place = Section | "training" | "trash";
/** What was changed and not saved; null: what was typed is no value. */
export type Draft = { [K in Key]?: Values[K] | null };

interface Settings {
  data: SettingsData | null; failed: boolean;
  draft: Draft; limit: string | null;
  base: Partial<Values>; // what the changed values were when they were changed
  moved: Key[]; // changed here and, meanwhile, elsewhere too
  busy: Place | null;
  said: { place: Place; tone: "ok" | "stop"; text: string; reload?: boolean } | null;
}
const nothing: Settings = { data: null, failed: false, draft: {}, base: {}, moved: [], limit: null, busy: null, said: null };
export const useSettings = create<Settings>(() => nothing);
const { setState: set, getState: get } = useSettings;
export const resetSettings = () => { newest++; set(nothing, true); };

const URL = "/api/settings";
const [READ_MS, SAVE_MS] = [15_000, 60_000]; // a restart of the device waits for the old one to end
let newest = 0;
/** Reads what is saved. What was changed here and is not saved stays. */
export async function loadSettings(): Promise<boolean> {
  const mine = ++newest;
  try {
    const data = await api<SettingsData>(URL, { timeout: READ_MS });
    if (mine === newest) set({ data, failed: false, ...rebased(get(), data.device.values) });
    return true;
  } catch { if (mine === newest) set({ failed: true }); return false; }
}
/** Reads them again when the arm or the control changed: what may be saved depends on it. */
export function useReadSettings() {
  const link = usePanel((panel) => panel.link);
  const now = useStatus((status) => [status.state, status.generation, status.operator, status.transitioning, status.worker_stale].join(), "");
  useEffect(() => { if (link === "open") void loadSettings(); }, [link, now]);
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const changedOnly = (draft: Draft, values: Values) => Object.fromEntries(Object.entries(draft).filter(([key, value]) => !same(value, values[key as Key]))) as Draft;
/** New saved values under what was changed here. Lists take both changes; another value is only told. */
function rebased({ draft, base, moved }: Settings, values: Values): Pick<Settings, "draft" | "base" | "moved"> {
  const next: Draft = { ...draft }, elsewhere = Object.keys(draft).filter((key) => key in base && !same(base[key as Key], values[key as Key])) as Key[];
  const [mine, old, now] = [draft, base, values].map((one) => one["datasets.read_roots"]);
  if (mine && old && now && elsewhere.includes("datasets.read_roots")) next["datasets.read_roots"] = [...now.filter((path) => mine.includes(path) || !old.includes(path)), ...mine.filter((path) => !old.includes(path) && !now.includes(path))];
  const left = changedOnly(next, values), keys = Object.keys(left) as Key[];
  return { draft: left, base: Object.fromEntries(keys.map((key) => [key, values[key]])), moved: keys.filter((key) => key !== "datasets.read_roots" && (moved.includes(key) || elsewhere.includes(key))) };
}
export function change<K extends Key>(key: K, value: Values[K] | null) {
  const { data, draft, base, moved, said } = get();
  if (data) set({ draft: changedOnly({ ...draft, [key]: value }, data.device.values), base: { ...base, [key]: data.device.values[key] }, moved: moved.filter((one) => one !== key), said: said?.place === "trash" ? said : null });
}
export const discard = (section: Section) => set(({ draft, moved }) => ({ draft: without(draft, section), moved: moved.filter((key) => sectionOf(key) !== section), said: null }));
const without = (draft: Draft, section: Section) => Object.fromEntries(Object.entries(draft).filter(([key]) => !(SECTIONS[section] as readonly string[]).includes(key))) as Draft;
export const changedIn = (draft: Draft, section: Section) => SECTIONS[section].filter((key) => key in draft);

/** Why this section cannot be saved now, or null. */
export function saveWhy({ data, draft }: Pick<Settings, "data" | "draft">, section: Section, operator: boolean): string | null {
  if (!operator) return text.why.control;
  const keys = changedIn(draft, section);
  return data && keys.map((key) => data.device.fields[key].locked).find(Boolean) || null;
}

async function saving(place: Place, ask: () => Promise<string>, after: () => void = () => {}) {
  if (get().busy) return;
  set({ busy: place, said: null });
  try {
    const done = await ask();
    after();
    const read = await loadSettings();
    set({ said: { place, tone: "ok", text: read ? done : `${done} ${text.settings.notRead}`, reload: !read } });
  } catch (error) {
    const { status, message } = error as ApiError;
    set({ said: { place, tone: "stop", text: message, reload: status === 409 && /changed/i.test(message) } });
    if (!status) void loadSettings(); // without an answer it may have been saved
  } finally { set({ busy: null }); }
}
async function send(changes: Draft, revision: string | null) {
  const { applied } = await api<{ applied: "live" | "restart" }>(`${URL}/device`, { method: "POST", body: { changes, revision }, timeout: SAVE_MS });
  return applied === "live" ? text.settings.savedLive : text.settings.savedRestart;
}
/** Takes a device file that was edited by hand into use as it is. */
export const saveFile = (place: Section) => saving(place, () => send({}, get().data?.device.revision ?? null), () => void loadDatasets());
export function saveSection(section: Section): Promise<void> {
  const { data, draft } = get();
  const keys = changedIn(draft, section);
  if (!data || !keys.length || keys.some((key) => draft[key] === null)) return Promise.resolve();
  const { values, revision } = data.device;
  const changes: Draft = Object.fromEntries(keys.map((key) => [key, draft[key]]));
  // The agent keeps the old folder readable by itself, but not when it is given the list.
  const old = values["datasets.write_root"], roots = changes["datasets.read_roots"];
  if (changes["datasets.write_root"] && roots && !roots.includes(old)) changes["datasets.read_roots"] = [...roots, old];
  return saving(section, () => send(changes, revision), () => {
    set(({ draft: now }) => ({ draft: Object.fromEntries(Object.entries(now).filter(([key, value]) => !(key in changes && same(value, draft[key as Key])))) }));
    if (section === "storage") void loadDatasets();
  });
}

/** Dollars in the form the agent takes, or null. */
export const amount = (typed: string) => (/^\d{1,4}(\.\d{1,2})?$/.test(typed.trim()) && Number(typed) >= 0.01 && Number(typed) <= 1000 ? typed.trim() : null);
export const setLimit = (limit: string | null) => set({ limit, said: null });
/** `raise`: the person said yes to a higher limit, which the agent asks for. */
export function saveLimit(max_job_usd: string, revision: string | null, raise: boolean) {
  return saving("training", async () => {
    await api(`${URL}/training`, { method: "POST", body: { max_job_usd, revision, confirm_increase: raise }, timeout: READ_MS });
    return text.settings.savedLive;
  }, () => set({ limit: null }));
}

/** `root`: the folder whose trash was shown. Another one can hold an entry of the same name. */
export const restoreEntry = ({ entry, name }: TrashEntry, root: string) => saving("trash", async () => {
  await api("/api/trash/restore", { method: "POST", body: { entry, root }, timeout: SAVE_MS });
  return text.settings.restored(name);
}, () => void loadDatasets());
/** Deletes only what the person saw in the question. */
export const emptyTrash = (rows: TrashEntry[], root: string) => saving("trash", async () => {
  const { deleted } = await api<{ deleted: number }>("/api/trash/empty", { method: "POST", body: { entries: rows.map(({ entry }) => entry), root }, timeout: SAVE_MS });
  return text.settings.emptied(deleted);
});
