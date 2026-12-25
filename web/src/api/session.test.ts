import { beforeEach, expect, test, vi } from "vitest";
import { json } from "../test/panel";
import { ApiError, api } from "./http";
import { launcherUrl, openSession, parsePairing, rememberLauncher } from "./session";

beforeEach(() => sessionStorage.clear());

test("the pairing ticket is read with or without a launcher port", () => {
  expect(parsePairing("#pair=abc")).toBe("abc");
  expect(parsePairing("#pair=abc&launcher=8100")).toBe("abc");
  expect(parsePairing("#/record")).toBeNull();
});

test("the device list of `armlab open` is remembered through a reload, and forgotten with a link that has none", () => {
  rememberLauncher("#pair=abc&launcher=8790");
  expect(launcherUrl()).toBe("http://127.0.0.1:8790/");
  rememberLauncher("#/settings"); // a reload
  expect(launcherUrl()).toBe("http://127.0.0.1:8790/");
  rememberLauncher("#pair=def");
  expect(launcherUrl()).toBeNull();
});
test("only a port number is taken from the link: the address is always this computer", () => {
  for (const bad of ["evil.example", "0", "70000", "80@evil.example", "8790/x", "-1", ""]) {
    rememberLauncher(`#pair=abc&launcher=${bad}`);
    expect(launcherUrl(), bad).toBeNull();
  }
});

test("requests after pairing carry the tab, and a reload proves the browser", async () => {
  const fetch = vi.fn(async (path: string) =>
    path === "/api/session" ? json({ tab: "tab-1", proof: "proof-1" }) : json({ ok: true }));
  vi.stubGlobal("fetch", fetch);
  await openSession("abc");
  await api("/api/status");
  await openSession(null);
  const calls = fetch.mock.calls as unknown as [string, RequestInit][];
  expect(JSON.parse(calls[0]![1].body as string)).toEqual({ ticket: "abc" });
  expect(new Headers(calls[1]![1].headers).get("X-Armlab-Tab")).toBe("tab-1");
  expect(new Headers(calls[2]![1].headers).get("X-Armlab-Browser")).toBe("proof-1");
});

test("a refusal keeps the reason the agent gave", async () => {
  vi.stubGlobal("fetch", async () => json({ error: "Take control in this tab first." }, 403));
  await expect(api("/api/x", { method: "POST" })).rejects.toMatchObject({ status: 403, message: "Take control in this tab first." });
  vi.stubGlobal("fetch", async () => new Response("<html>", { status: 502 }));
  await expect(api("/api/x")).rejects.toMatchObject({ status: 502, message: "HTTP 502" });
  vi.stubGlobal("fetch", async () => { throw new TypeError("failed to fetch"); });
  await expect(api("/api/x")).rejects.toMatchObject({ status: 0, code: "net" });
  await expect(api("/api/x")).rejects.toBeInstanceOf(ApiError);
});
