import { expect, test, vi } from "vitest";

test("the kind of camera picture is remembered in this browser", async () => {
  localStorage.clear();
  vi.resetModules();
  const { setPrefs } = await import("./prefs");
  setPrefs({ recorded: true });
  vi.resetModules();
  expect((await import("./prefs")).usePrefs.getState().recorded).toBe(true);
  localStorage.clear();
  vi.resetModules();
  expect((await import("./prefs")).usePrefs.getState().recorded).toBe(false);
});

test("assistant window form, position and bubble position are persisted", async () => {
  localStorage.clear();
  vi.resetModules();
  const { setPrefs } = await import("./prefs");
  setPrefs({
    assistantForm: "window",
    assistantWindow: { x: 140, y: 120, w: 380, h: 520 },
    assistantBubble: { x: 220, y: 610 },
  });
  vi.resetModules();
  const state = (await import("./prefs")).usePrefs.getState();
  expect(state.assistantForm).toBe("window");
  expect(state.assistantWindow).toEqual({ x: 140, y: 120, w: 380, h: 520 });
  expect(state.assistantBubble).toEqual({ x: 220, y: 610 });
});

test.each([
  ["invalid json", "{not json"],
  ["null json", "null"],
  ["array json", "[1,2,3]"],
  ["number json", "42"],
  ["corrupt assistant fields", JSON.stringify({
    assistantForm: "flying",
    assistantWindow: { x: "bad", y: 10, w: -5, h: null },
    assistantBubble: { x: Number.NaN, y: "nope" },
    side: "broken",
  })],
  ["zero or negative window size", JSON.stringify({
    assistantForm: "bubble",
    assistantWindow: { x: 100, y: 100, w: 0, h: 400 },
    assistantBubble: { x: 120, y: 500 },
  })],
])("corrupt prefs fall back to defaults: %s", async (_name, raw) => {
  localStorage.setItem("armlab.panel", raw);
  vi.resetModules();
  const state = (await import("./prefs")).usePrefs.getState();
  expect(["dock", "window", "bubble"]).toContain(state.assistantForm);
  if (_name === "zero or negative window size") {
    expect(state.assistantForm).toBe("bubble");
    expect(state.assistantWindow).toBeNull();
    expect(state.assistantBubble).toEqual({ x: 120, y: 500 });
  } else {
    expect(state.assistantForm).toBe("dock");
    expect(state.assistantWindow).toBeNull();
    expect(state.assistantBubble).toBeNull();
    expect(state.side).toEqual({});
  }
});

test("setPrefs merges only changed fields onto the latest stored prefs without clobbering another tab", async () => {
  localStorage.clear();
  vi.resetModules();
  const { setPrefs, usePrefs } = await import("./prefs");
  setPrefs({ assistantForm: "window", side: { operate: "assistant" }, views: { operate: { grid: false } } });

  // Simulate another tab writing newer assistantForm, side.record, and views.run to localStorage
  const otherTab = {
    ...JSON.parse(localStorage.getItem("armlab.panel")!),
    assistantForm: "bubble",
    side: { operate: "assistant", record: "controls" },
    views: { operate: { grid: false }, run: { grid: true } },
  };
  localStorage.setItem("armlab.panel", JSON.stringify(otherTab));

  // Tab 1 changes an unrelated pref -> its own in-memory form stays "window", disk keeps Tab 2's "bubble"
  setPrefs({ recorded: true });
  expect(usePrefs.getState().assistantForm).toBe("window");
  expect(JSON.parse(localStorage.getItem("armlab.panel")!)).toMatchObject({
    recorded: true,
    assistantForm: "bubble",
    side: { operate: "assistant", record: "controls" },
    views: { operate: { grid: false }, run: { grid: true } },
  });

  // Tab 1 changes only side.operate -> disk keeps Tab 2's side.record too
  setPrefs({ side: { ...usePrefs.getState().side, operate: "controls" } });
  expect(JSON.parse(localStorage.getItem("armlab.panel")!).side).toEqual({
    operate: "controls",
    record: "controls",
  });
});
