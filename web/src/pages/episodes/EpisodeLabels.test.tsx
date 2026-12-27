import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, beforeEach, expect, test, vi } from "vitest";
import { App } from "../../App";
import { EPISODE_PAGE } from "../../api/episodes";
import { live } from "../../api/live";
import { loadRenderer } from "../../stage/loadRenderer";
import { resetRecording } from "../../state/recording";
import { json, resetPanel, robot, screenWidth } from "../../test/panel";

vi.mock("../../stage/loadRenderer", () => ({ loadRenderer: vi.fn() }));
const renderer = { attach: vi.fn(), detach: vi.fn(), setSafeArea: vi.fn(), setView: vi.fn(), setLive: vi.fn(), key: vi.fn(() => false), setJoints: vi.fn(), setTable: vi.fn(), turnGripper: vi.fn(), markJoint: vi.fn() };

const FPS = 30;
const row = (index: number, over = {}) => ({ index, length: 60 + index, duration_s: (60 + index) / FPS, task: "pick", problems: [] as string[], success: null as boolean | null, ...over });
let rows: ReturnType<typeof row>[];
let proposalsAnswer: () => Response;

const detail = (index: number) => {
  const { length } = rows[index]!;
  const t = Array.from({ length }, (_, frame) => frame / FPS);
  return { ...rows[index], fps: FPS, cameras: ["front", "wrist"], joints: ["pan.pos", "jaw.pos"], source: "real", gripper_turn: 0, t, action: t.map((_, i) => [i, 50]), state: t.map((_, i) => [i, 49]) };
};
const frames = (index: number) => {
  const { length } = rows[index]!;
  return new Response(new Float32Array(Array.from({ length }, (_, i) => [i / FPS, i, 50, i, 49]).flat()).buffer);
};
const number = (path: string) => Number(/episodes\/(\d+)/.exec(path)![1]);

beforeAll(async () => { await import("./Episodes"); });
beforeEach(() => {
  localStorage.clear();
  screenWidth(1366);
  resetPanel({});
  resetRecording();
  vi.clearAllMocks();
  vi.mocked(loadRenderer).mockResolvedValue(renderer as never);
  rows = [row(0), row(1, { problems: ["timing"] }), row(2, { success: false })];
  proposalsAnswer = () => json({ proposals: [] });
  URL.createObjectURL = vi.fn(() => "blob:clip");
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(live, "joints").mockReturnValue(() => {});
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(async () => {});
  vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  vi.stubGlobal("fetch", vi.fn(async (path: string) => {
    const [route, query] = path.split("?");
    if (route === "/api/assistant/proposals") return proposalsAnswer();
    if (route === "/api/robot") return json(robot);
    if (route === "/api/datasets") return json({ datasets: [{ name: "pencil", dataset_id: "a/b" }] });
    if (route === "/api/episodes") {
      const around = rows.findIndex(({ index }) => index === Number(new URLSearchParams(query).get("around")));
      const offset = Math.max(0, Math.floor(around / EPISODE_PAGE) * EPISODE_PAGE);
      return json({ total: rows.length, offset, fps: FPS, cameras: ["front", "wrist"], quality_known: true, episodes: rows.slice(offset, offset + EPISODE_PAGE) });
    }
    if (route?.endsWith("/clip")) return new Response(new Blob(["mp4"], { type: "video/mp4" }));
    if (route?.endsWith("/frames")) return frames(number(path));
    if (route?.startsWith("/api/episodes/")) return json(detail(number(path)));
    return json({ ok: true });
  }));
});

const settle = () => act(async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); await new Promise((done) => setTimeout(done, 0)); });
async function open(episode = 1) {
  location.hash = `#/datasets/a%2Fb/episodes/${episode}`;
  const page = render(<App />);
  await screen.findByRole("heading", { name: `Episode ${episode}` });
  await settle();
  return page;
}

test("AI labels mark episodes cleanly, show muted completed and note with caveat", async () => {
  proposalsAnswer = () => json({
    proposals: [{
      id: "l1", kind: "episode_labels", by: "Claude", created_at: 1_766_000_000, reason: "Checked all episodes.",
      dataset: "pencil", dataset_id: "a/b", steps: null, batch_size: null, continue_from: null, episodes: null, problem: null,
      labels: [
        { episode: 1, verdict: "completed", why: null, seen: "The cube is inside the bin." },
        { episode: 2, verdict: "failed", why: "drop", seen: "The cube fell on the table." },
        { episode: 3, verdict: "cut_short", why: null, seen: "The recording ended mid-reach." },
      ],
    }],
  });
  resetPanel({ operator: false });
  await open(2);
  const list = screen.getByRole("navigation", { name: "Episodes" });
  const ep1 = within(list).getByRole("button", { name: /Episode 1/ });
  const ep2 = within(list).getByRole("button", { name: /Episode 2/ });
  const ep3 = within(list).getByRole("button", { name: /Episode 3/ });
  expect(ep1).toHaveTextContent("AI: completed");
  expect(ep2).toHaveTextContent("AI: failed");
  expect(ep2).toHaveTextContent("Timing");
  expect(ep3).toHaveTextContent("AI: cut short");
  expect(ep3).toHaveTextContent("Not in the bin");
  const doneBadge = within(ep1).getByText("AI: completed");
  const failBadge = within(ep2).getByText("AI: failed");
  expect(doneBadge.className).not.toBe(failBadge.className);
  expect(screen.getByText("2 to look at")).toBeVisible();
  expect(screen.getByRole("button", { name: "Next" })).toBeEnabled();
  expect(screen.getByText(/The cube fell on the table\./)).toBeVisible();
  expect(screen.getByText(/Dropped it on the way/)).toBeVisible();
  expect(screen.getByText("It can be wrong. You decide.")).toBeVisible();
});

test("labels with a problem or from another dataset are never shown", async () => {
  proposalsAnswer = () => json({
    proposals: [
      {
        id: "l1", kind: "episode_labels", by: "Claude", created_at: 100, reason: "Old",
        dataset: "pencil", dataset_id: "a/b", steps: null, batch_size: null, continue_from: null, episodes: null,
        problem: "No longer valid: dataset changed.",
        labels: [{ episode: 1, verdict: "failed", why: "miss", seen: "Missed." }],
      },
      {
        id: "l2", kind: "episode_labels", by: "Claude", created_at: 200, reason: "Other",
        dataset: "other", dataset_id: "other/ds", steps: null, batch_size: null, continue_from: null, episodes: null, problem: null,
        labels: [{ episode: 1, verdict: "unsure", why: null, seen: "Cannot tell." }],
      },
    ],
  });
  await open(1);
  expect(screen.queryByText(/AI:/)).toBeNull();
  expect(screen.queryByText(/to look at/)).toBeNull();
  expect(screen.queryByText("It can be wrong. You decide.")).toBeNull();
});

test("Next steps across pages and wraps back to the first flagged episode", async () => {
  rows = Array.from({ length: 450 }, (_, index) => row(index));
  proposalsAnswer = () => json({
    proposals: [{
      id: "l1", kind: "episode_labels", by: "Claude", created_at: 200, reason: "Checked",
      dataset: "pencil", dataset_id: "a/b", steps: null, batch_size: null, continue_from: null, episodes: null, problem: null,
      labels: [
        { episode: 3, verdict: "unsure", why: null, seen: "Blocked view." },
        { episode: 10, verdict: "completed", why: null, seen: "In the bin." },
        { episode: 205, verdict: "failed", why: "grip", seen: "Slipped." },
        { episode: 410, verdict: "cut_short", why: null, seen: "Stopped early." },
      ],
    }],
  });
  await open(1);
  expect(screen.getByText("3 to look at")).toBeVisible();
  const next = () => screen.getByRole("button", { name: "Next" });
  await userEvent.click(next());
  expect(await screen.findByRole("heading", { name: "Episode 3" })).toBeVisible();
  await userEvent.click(next());
  expect(await screen.findByRole("heading", { name: "Episode 205" })).toBeVisible();
  await userEvent.click(next());
  expect(await screen.findByRole("heading", { name: "Episode 410" })).toBeVisible();
  await userEvent.click(next());
  expect(await screen.findByRole("heading", { name: "Episode 3" })).toBeVisible();
});

test("two apps labeling the same episode show both notes and newest in the list", async () => {
  proposalsAnswer = () => json({
    proposals: [
      {
        id: "l-old", kind: "episode_labels", by: "Codex", created_at: 100, reason: "First pass",
        dataset: "pencil", dataset_id: "a/b", steps: null, batch_size: null, continue_from: null, episodes: null, problem: null,
        labels: [{ episode: 1, verdict: "completed", why: null, seen: "Looks inside." }],
      },
      {
        id: "l-new", kind: "episode_labels", by: "Claude", created_at: 200, reason: "Second pass",
        dataset: "pencil", dataset_id: "a/b", steps: null, batch_size: null, continue_from: null, episodes: null, problem: null,
        labels: [{ episode: 1, verdict: "failed", why: "miss", seen: "Landed beside the bin." }],
      },
    ],
  });
  await open(1);
  const list = screen.getByRole("navigation", { name: "Episodes" });
  expect(within(list).getByRole("button", { name: /Episode 1/ })).toHaveTextContent("AI: failed");
  expect(screen.getByText(/Landed beside the bin\./)).toBeVisible();
  expect(screen.getByText(/Looks inside\./)).toBeVisible();
  expect(screen.getByText("Claude")).toBeVisible();
  expect(screen.getByText("Codex")).toBeVisible();
});

test("a failed proposals fetch leaves the episode page working without labels", async () => {
  proposalsAnswer = () => json({ error: "unavailable" }, 500);
  await open(1);
  expect(screen.getByRole("heading", { name: "Episode 1" })).toBeVisible();
  expect(document.querySelectorAll("video")).toHaveLength(2);
  expect(screen.queryByText(/AI:/)).toBeNull();
  expect(screen.queryByText(/to look at/)).toBeNull();
});

test("an episode that one app doubts stays to look at when a newer one calls it completed", async () => {
  const from = (id: string, by: string, created_at: number, verdict: string, seen: string) => ({
    id, kind: "episode_labels", by, created_at, reason: "Checked", dataset: "pencil", dataset_id: "a/b", steps: null, batch_size: null,
    continue_from: null, episodes: null, problem: null, labels: [{ episode: 1, verdict, why: null, seen }],
  });
  proposalsAnswer = () => json({ proposals: [from("new", "Claude", 200, "completed", "Looks inside."), from("old", "Codex", 100, "failed", "Beside the bin.")] });
  await open(1);
  expect(screen.getByText("1 to look at")).toBeVisible();
  const list = screen.getByRole("navigation", { name: "Episodes" });
  expect(within(list).getByRole("button", { name: /Episode 1/ })).toHaveTextContent("AI: failed");
});

test("labels stay when a later request for them fails", async () => {
  proposalsAnswer = () => json({
    proposals: [{
      id: "l1", kind: "episode_labels", by: "Claude", created_at: 200, reason: "Checked", dataset: "pencil", dataset_id: "a/b", steps: null, batch_size: null,
      continue_from: null, episodes: null, problem: null, labels: [{ episode: 1, verdict: "unsure", why: null, seen: "Blocked view." }],
    }],
  });
  await open(1);
  expect(screen.getByText("1 to look at")).toBeVisible();
  const asked = vi.fn(() => json({ error: "unavailable" }, 500));
  proposalsAnswer = asked;
  document.dispatchEvent(new Event("visibilitychange")); // back in the tab: it asks at once
  await settle();
  expect(asked).toHaveBeenCalled();
  expect(screen.getByText("1 to look at")).toBeVisible();
});
