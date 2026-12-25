import { beforeEach, expect, test, vi } from "vitest";
import { json, resetPanel } from "../test/panel";
import { settings, values } from "../test/settings";
import { amount, change, changedIn, discard, emptyTrash, loadSettings, resetSettings, restoreEntry, saveFile, saveLimit, saveSection, saveWhy, setLimit, useSettings, type SettingsData } from "./settings";

let data: SettingsData, posts: { path: string; body: unknown }[], refuse: (() => Response) | null;
const get = useSettings.getState;
beforeEach(async () => {
  resetPanel(); resetSettings();
  data = settings(); posts = []; refuse = null;
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    if (options?.method !== "POST") return path === "/api/settings" ? json(data) : json({ datasets: [] });
    posts.push({ path, body: JSON.parse(options.body as string) });
    if (refuse) return refuse();
    return json({ backup: "desk.bak", changed: [], applied: "live", deleted: 2, name: "cup" });
  }));
  await loadSettings();
});

test("only what was changed is sent, with the revision it was read at", async () => {
  change("preview.fps", 20); change("preview.width", 320); change("preview.width", 640); // back as it was
  expect(changedIn(get().draft, "picture")).toEqual(["preview.fps"]);
  await saveSection("picture");
  expect(posts).toEqual([{ path: "/api/settings/device", body: { changes: { "preview.fps": 20 }, revision: "r1" } }]);
  expect(get()).toMatchObject({ draft: {}, busy: null, said: { place: "picture", tone: "ok", text: "Saved. It is in use now." } });
});
test("the sections are saved apart: what was changed in another one stays", async () => {
  change("preview.fps", 20); change("loop.record_hz", 15);
  await saveSection("recording");
  expect(posts[0]!.body).toMatchObject({ changes: { "loop.record_hz": 15 } });
  expect(get().draft).toEqual({ "preview.fps": 20 });
  discard("picture");
  expect(get().draft).toEqual({});
});
test("a value that is none is never sent", async () => {
  change("preview.fps", null);
  await saveSection("picture");
  expect(posts).toEqual([]);
});
test("the old folder stays readable, also when the list was changed too", async () => {
  change("datasets.write_root", "/new");
  await saveSection("storage");
  expect(posts[0]!.body).toMatchObject({ changes: { "datasets.write_root": "/new" } }); // the agent adds the old one itself
  change("datasets.write_root", "/new"); change("datasets.read_roots", []);
  await saveSection("storage");
  expect(posts[1]!.body).toMatchObject({ changes: { "datasets.write_root": "/new", "datasets.read_roots": ["/data/sets"] } });
});
test("a file that changed meanwhile: what was changed here stays, and is saved on the new revision", async () => {
  change("preview.fps", 20);
  refuse = () => json({ error: "The file changed. Reload settings." }, 409);
  await saveSection("picture");
  expect(get()).toMatchObject({ draft: { "preview.fps": 20 }, said: { tone: "stop", reload: true } });
  data = settings({ values: { ...values, "preview.width": 320 }, device: { revision: "r2" } }); refuse = null;
  await loadSettings();
  expect(get().draft).toEqual({ "preview.fps": 20 });
  await saveSection("picture");
  expect(posts[1]!.body).toEqual({ changes: { "preview.fps": 20 }, revision: "r2" });
});
test("another folder came into use: the page is read again, and nothing was deleted", async () => {
  refuse = () => json({ error: "The dataset folder changed. Look at its trash again." }, 409);
  await emptyTrash([{ entry: "a-1", name: "a", deleted_at: "", bytes: 1 }], "/data/sets");
  expect(get().said).toMatchObject({ place: "trash", tone: "stop", reload: true });
});
test("a file that was edited by hand is used without changing anything", async () => {
  data = settings({ device: { changed_on_disk: true, revision: "r9" } });
  await loadSettings();
  await saveFile("picture");
  expect(posts).toEqual([{ path: "/api/settings/device", body: { changes: {}, revision: "r9" } }]);
});
test("a refusal that is no conflict offers no reading again", async () => {
  change("datasets.write_root", "/gone");
  refuse = () => json({ error: "This folder cannot be written." }, 400);
  await saveSection("storage");
  expect(get().said).toEqual({ place: "storage", tone: "stop", text: "This folder cannot be written.", reload: false });
  expect(get().draft).toEqual({ "datasets.write_root": "/gone" });
});
test("without an answer the settings are read again: they may have been saved", async () => {
  change("preview.fps", 20);
  refuse = () => { data = settings({ values: { "preview.fps": 20 } }); throw new TypeError("offline"); };
  await saveSection("picture");
  await vi.waitFor(() => expect(get().draft).toEqual({}));
  expect(posts).toHaveLength(1); // and never sent twice
});
test("why something cannot be saved: only what was changed counts", async () => {
  data = settings({ reconnect: "Disconnect the arm first." });
  await loadSettings();
  change("loop.record_hz", 15);
  expect(saveWhy(get(), "recording", true)).toBeNull();
  change("record.streaming_encode", true);
  expect(saveWhy(get(), "recording", true)).toBe("Disconnect the arm first.");
  expect(saveWhy(get(), "recording", false)).toMatch(/control/);
});
test.each([["10", "10"], [" 0.01 ", "0.01"], ["1000", "1000"], ["0", null], ["0.001", null], ["1000.01", null], ["1e2", null], ["-5", null], ["", null], ["12,50", null]])("%j dollars", (typed, wanted) => {
  expect(amount(typed)).toBe(wanted);
});
test("the limit is raised only with a yes", async () => {
  setLimit("20");
  await saveLimit("20", "t1", true);
  expect(posts).toEqual([{ path: "/api/settings/training", body: { max_job_usd: "20", revision: "t1", confirm_increase: true } }]);
  expect(get().limit).toBeNull();
});
test("only the entries that were asked about are deleted", async () => {
  const row = { entry: "a-1", name: "a", deleted_at: "", bytes: 1 };
  await emptyTrash([row], "/data/sets");
  await restoreEntry(row, "/data/sets");
  expect(posts).toEqual([{ path: "/api/trash/empty", body: { entries: ["a-1"], root: "/data/sets" } }, { path: "/api/trash/restore", body: { entry: "a-1", root: "/data/sets" } }]);
  expect(get().said).toMatchObject({ place: "trash", tone: "ok", text: '"a" is back in the list.' });
});
test("an older answer that comes late does not replace a newer one", async () => {
  const waiting: ((answer: Response) => void)[] = [];
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => waiting.push(resolve))));
  const old = loadSettings(), now = loadSettings();
  waiting[1]!(json(settings({ device: { revision: "new" } })));
  await now;
  waiting[0]!(json(settings({ device: { revision: "old" } })));
  await old;
  expect(get().data!.device.revision).toBe("new");
});
test("a second press while something is saved sends nothing", async () => {
  change("preview.fps", 20);
  await Promise.all([saveSection("picture"), saveSection("picture")]);
  expect(posts).toHaveLength(1);
});
test("folders that two tabs added are both kept", async () => {
  data = settings({ values: { "datasets.read_roots": ["/a", "/old"] } });
  await loadSettings();
  change("datasets.read_roots", ["/a", "/b"]); // added /b, took out /old
  data = settings({ values: { "datasets.read_roots": ["/a", "/old", "/c"] }, device: { revision: "r2" } });
  await loadSettings();
  expect(get().draft["datasets.read_roots"]).toEqual(["/a", "/c", "/b"]);
});
test("a value that somebody else changed meanwhile is told before it is replaced", async () => {
  change("preview.fps", 20); change("preview.quality", 50);
  data = settings({ values: { "preview.fps": 10 }, device: { revision: "r2" } });
  await loadSettings();
  expect(get().draft).toEqual({ "preview.fps": 20, "preview.quality": 50 });
  expect(get().moved).toEqual(["preview.fps"]);
  await loadSettings(); // still so
  expect(get().moved).toEqual(["preview.fps"]);
  change("preview.fps", 25); // seen
  expect(get().moved).toEqual([]);
});
test("both chose the same: nothing is left to save", async () => {
  change("preview.fps", 20);
  data = settings({ values: { "preview.fps": 20 } });
  await loadSettings();
  expect(get()).toMatchObject({ draft: {}, moved: [] });
});
test("saved, but the values cannot be read again: that is said", async () => {
  change("preview.fps", 20);
  const answer = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => (options?.method === "POST" || path !== "/api/settings" ? answer(path, options) : json({}, 500))));
  await saveSection("picture");
  expect(get()).toMatchObject({ failed: true, said: { place: "picture", reload: true, text: expect.stringContaining("could not be read again") } });
});
