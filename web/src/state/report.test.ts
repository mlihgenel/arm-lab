import { expect, test } from "vitest";
import { front, status } from "../test/panel";
import { report, scrub } from "./report";

test("the report has no home folder, user name or token", () => {
  const dirty = [
    "/Users/alice/data/cup failed", "/home/alice/x", "C:\\Users\\alice\\data", "owner alice, not malice", "hf_AbCdEfGhIjKlMnOpQrSt",
    "Authorization: Bearer abc.def-ghi", "http://127.0.0.1:8000/next#pair=S3cr3t_-x", "token=zzz999", "https://bob:pw123@host/x", "mail bob@example.org",
    "/dev/tty.usbmodem5AB0181234", "robot-of-carol.local answered", "carol-hub/pencil",
  ].join("\n");
  const clean = scrub(dirty, ["robot-of-carol.local", "carol-hub"]);
  for (const secret of ["/Users/", "/home/", "C:\\Users", "AbCdEf", "abc.def", "S3cr3t", "zzz999", "pw123", "bob@", "5AB0181234", "carol"]) expect(clean).not.toContain(secret);
  expect(clean).toContain("not malice"); // a word that only holds the name stays
  expect(clean.replace("malice", "")).not.toContain("alice");
  expect(clean).toContain("~/data/cup failed");
});
test("a name with signs of its own, and none, do no harm", () => {
  expect(scrub("a (x) b", ["(x)", "", "a"])).toBe("a … b"); // one letter is no name
});
const events = [{ id: 1, at: new Date(2026, 0, 2, 3, 4, 5), text: "Error in /Users/alice/a", error: true, count: 2 }];
test("what a helper needs is in it", () => {
  const made = report({
    status: status({ state: "ERROR", message: "alice/set cannot be written", versions: { agent: "0.9", lerobot: "0.7.1", lerobot_commit: null }, cameras: front, metrics: { tick_p99_ms: 3.21 }, host: { cpu_agent_pct: 31, disk_free_gb: 38.4 } as never }),
    found: [{ key: "a", tone: "stop", text: "It broke" }], doctor: { ok: false, failed: 1, warnings: 0, checks: [{ id: "x", status: "fail", name: "FFmpeg", detail: "/Users/alice/bin", fix: "Install it" }, { id: "y", status: "ok", name: "Python", detail: "3.12", fix: "" }] }, events, names: [],
  });
  for (const part of ["agent 0.9", "lerobot 0.7.1", "Error", "It broke", "FFmpeg", "Install it", "tick_p99_ms: 3.21", "disk_free_gb: 38.4", "front", "03:04:05", "×2"]) expect(made).toContain(part);
  expect(made).not.toContain("alice");
  expect(made).not.toContain("Python"); // only the checks that failed
});
test("a report can be made without a connection", () => {
  expect(report({ status: null, found: [], doctor: null, events: [], names: [] })).toContain("No status");
});
