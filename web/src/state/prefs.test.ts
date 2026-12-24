import { expect, test, vi } from "vitest";

test("the kind of camera picture is remembered in this browser", async () => {
  const { setPrefs } = await import("./prefs");
  setPrefs({ recorded: true });
  vi.resetModules();
  expect((await import("./prefs")).usePrefs.getState().recorded).toBe(true);
  localStorage.clear();
  vi.resetModules();
  expect((await import("./prefs")).usePrefs.getState().recorded).toBe(false);
});
