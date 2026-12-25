import { beforeEach, expect, test, vi } from "vitest";
import { json, resetPanel } from "../test/panel";
import { loadLogin, resetHub, signIn, signOut, useHub } from "./hub";

const idle = { state: "idle", user_code: null, url: null, expires_in: null, user: null, error: null, sign_in_problem: null, sign_out_problem: null };
let login: Record<string, unknown>, account: Record<string, unknown>, asked: string[], refuse: string;
beforeEach(() => {
  resetPanel(); resetHub(); asked = []; refuse = ""; login = idle;
  account = { state: "no_login", user: null, orgs: [], token_source: null, computer: "orin", checked_at: null, reason: null };
  vi.stubGlobal("fetch", vi.fn(async (path: string, options?: RequestInit) => {
    asked.push(`${options?.method ?? "GET"} ${path}`);
    if (options?.method === "POST") return refuse ? json({ error: refuse }, 409) : json({ ok: true });
    return json(path.startsWith("/api/hub/login") ? login : account);
  }));
});
test("a sign-in that ends while the page is open is news, and the account is read again", async () => {
  login = { ...idle, state: "waiting", user_code: "AB-12", url: "https://huggingface.co/device", expires_in: 60 };
  await signIn();
  expect(useHub.getState()).toMatchObject({ sending: null, login: { user_code: "AB-12" } });
  login = { ...idle, state: "done", user: "alice" }; account = { ...account, state: "signed_in", user: "alice" };
  await loadLogin();
  expect(useHub.getState()).toMatchObject({ user: "alice", account: { user: "alice" } });
});
test("an old success is no news", async () => {
  login = { ...idle, state: "done", user: "alice" };
  await loadLogin();
  expect(useHub.getState().user).toBe("");
});
test("a refusal is said, and nothing is sent twice at once", async () => {
  refuse = "A transfer uses the login.";
  await Promise.all([signOut(), signOut()]);
  expect(asked.filter((one) => one === "POST /api/hub/logout")).toHaveLength(1);
  expect(useHub.getState()).toMatchObject({ error: "A transfer uses the login.", sending: null });
});
test("an older answer about the sign-in that comes late is left out", async () => {
  const waiting: ((answer: Response) => void)[] = [];
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => waiting.push(resolve))));
  const old = loadLogin(), now = loadLogin();
  waiting[1]!(json({ ...idle, state: "waiting", user_code: "NEW" }));
  await now;
  waiting[0]!(json({ ...idle, state: "waiting", user_code: "OLD" }));
  await old;
  expect(useHub.getState().login?.user_code).toBe("NEW");
});
test("after signing out the account is read again", async () => {
  await signOut();
  expect(asked.at(-1)).toBe("GET /api/hub");
  expect(useHub.getState().account?.state).toBe("no_login");
});
